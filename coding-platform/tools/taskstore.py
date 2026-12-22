"""Persistent task store: every task, its state history, checkpoints and result survive restarts (SQLite, no server).

States and the only transitions allowed between them:
  QUEUED -> PLANNING | EXECUTING | CANCELLED
  PLANNING -> ANALYSING | ASSIGNED | EXECUTING | FAILED | CANCELLED
  ANALYSING -> ASSIGNED | EXECUTING | FAILED | CANCELLED
  ASSIGNED -> EXECUTING | FAILED | CANCELLED
  EXECUTING -> TESTING | REVIEWING | COMPLETED | DEBUGGING | FAILED | CANCELLED | QUEUED (interrupted, will resume)
  TESTING -> DEBUGGING | REVIEWING | COMPLETED | FAILED | CANCELLED
  DEBUGGING -> EXECUTING | TESTING | FAILED | CANCELLED
  REVIEWING -> COMPLETED | DEBUGGING | FAILED | CANCELLED
  COMPLETED, FAILED, CANCELLED are final.
Every move into EXECUTING counts an attempt; past max_attempts the task fails instead (no endless agent loops).
A task past its deadline fails on its next transition. Tasks found running at start-up whose process is gone are
put back to QUEUED (attempts left) or FAILED (none left) by recover().
"""
import json, os, sqlite3, sys, threading, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import AI_HOME  # noqa: E402

STATES = ["QUEUED", "PLANNING", "ANALYSING", "ASSIGNED", "EXECUTING", "TESTING", "DEBUGGING", "REVIEWING",
          "COMPLETED", "FAILED", "CANCELLED"]
FINAL = {"COMPLETED", "FAILED", "CANCELLED"}
ACTIVE = set(STATES) - FINAL - {"QUEUED"}
ALLOWED = {
    "QUEUED": {"PLANNING", "EXECUTING", "CANCELLED", "FAILED"},
    "PLANNING": {"ANALYSING", "ASSIGNED", "EXECUTING", "FAILED", "CANCELLED"},
    "ANALYSING": {"ASSIGNED", "EXECUTING", "FAILED", "CANCELLED"},
    "ASSIGNED": {"EXECUTING", "FAILED", "CANCELLED"},
    "EXECUTING": {"TESTING", "REVIEWING", "COMPLETED", "DEBUGGING", "FAILED", "CANCELLED", "QUEUED"},
    "TESTING": {"DEBUGGING", "REVIEWING", "COMPLETED", "FAILED", "CANCELLED"},
    "DEBUGGING": {"EXECUTING", "TESTING", "FAILED", "CANCELLED"},
    "REVIEWING": {"COMPLETED", "DEBUGGING", "FAILED", "CANCELLED"},
}
MIGRATIONS = [
    # 1: tasks, their events and checkpoints
    """CREATE TABLE tasks (
         id TEXT PRIMARY KEY, kind TEXT NOT NULL, prompt TEXT NOT NULL, repo TEXT, test TEXT,
         state TEXT NOT NULL, agent TEXT, model TEXT, skill TEXT,
         attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3,
         deadline REAL, pid INTEGER, log TEXT, branch TEXT, result TEXT, error TEXT,
         created REAL NOT NULL, updated REAL NOT NULL);
       CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES tasks(id),
         ts REAL NOT NULL, state TEXT NOT NULL, message TEXT, data TEXT);
       CREATE INDEX events_task ON events(task_id, id);
       CREATE TABLE checkpoints (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES tasks(id),
         ts REAL NOT NULL, label TEXT NOT NULL, commit_sha TEXT, data TEXT);""",
    # 2: audit log of engine actions (who, what, result); never request bodies or tokens
    """CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT NOT NULL, client TEXT,
         action TEXT NOT NULL, target TEXT, status INTEGER, detail TEXT);
       CREATE INDEX audit_ts ON audit(ts);""",
]


class TransitionError(ValueError):
    pass


class Store:
    def __init__(self, path=None):
        self.path = path or os.path.join(AI_HOME, "run", "tasks.db")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    def migrate(self):
        with self.lock, self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = self.db.execute("SELECT version FROM schema_version").fetchone()
            v = row[0] if row else 0
            if not row:
                self.db.execute("INSERT INTO schema_version VALUES (0)")
            for i, sql in enumerate(MIGRATIONS[v:], start=v + 1):
                self.db.executescript(sql)
                self.db.execute("UPDATE schema_version SET version = ?", (i,))
        return self.version()

    def version(self):
        return self.db.execute("SELECT version FROM schema_version").fetchone()[0]

    # ---------------------------------------------------------------- tasks
    def create(self, kind, prompt, repo=None, test=None, agent=None, model=None, skill=None, max_attempts=3,
               budget_seconds=None, task_id=None, log=None):
        if not prompt or not str(prompt).strip():
            raise ValueError("prompt is required")
        now = time.time()
        tid = task_id or (time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
        with self.lock, self.db:
            self.db.execute("""INSERT INTO tasks (id, kind, prompt, repo, test, state, agent, model, skill, max_attempts,
                               deadline, log, created, updated) VALUES (?,?,?,?,?,'QUEUED',?,?,?,?,?,?,?,?)""",
                            (tid, kind, prompt, repo, test, agent, model, skill, int(max_attempts),
                             now + budget_seconds if budget_seconds else None, log, now, now))
            self._event(tid, "QUEUED", "created", {"kind": kind})
        return tid

    def _event(self, tid, state, message, data=None):
        self.db.execute("INSERT INTO events (task_id, ts, state, message, data) VALUES (?,?,?,?,?)",
                        (tid, time.time(), state, message, json.dumps(data) if data is not None else None))

    def get(self, tid, events=True):
        r = self.db.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        if not r:
            raise KeyError(tid)
        t = dict(r)
        t["result"] = json.loads(t["result"]) if t["result"] else None
        if events:
            t["events"] = [dict(e, data=json.loads(e["data"]) if e["data"] else None)
                           for e in self.db.execute("SELECT ts, state, message, data FROM events WHERE task_id = ? ORDER BY id", (tid,))]
            t["checkpoints"] = [dict(c) for c in self.db.execute(
                "SELECT ts, label, commit_sha, data FROM checkpoints WHERE task_id = ? ORDER BY id", (tid,))]
        return t

    def list(self, limit=100, states=None):
        q, args = "SELECT * FROM tasks", []
        if states:
            q += " WHERE state IN (%s)" % ",".join("?" * len(states)); args += list(states)
        q += " ORDER BY created DESC LIMIT ?"; args.append(int(limit))
        out = []
        for r in self.db.execute(q, args):
            t = dict(r); t["result"] = json.loads(t["result"]) if t["result"] else None; out.append(t)
        return out

    def transition(self, tid, new, message="", data=None, **fields):
        """Move a task to `new` if the state machine allows it; enforces attempts and the deadline. Returns the new state."""
        if new not in STATES:
            raise TransitionError(f"unknown state {new}")
        with self.lock, self.db:
            r = self.db.execute("SELECT state, attempts, max_attempts, deadline FROM tasks WHERE id = ?", (tid,)).fetchone()
            if not r:
                raise KeyError(tid)
            cur = r["state"]
            if cur in FINAL:
                raise TransitionError(f"task {tid} is already {cur}")
            if new not in ALLOWED[cur]:
                raise TransitionError(f"{cur} -> {new} is not allowed")
            now = time.time()
            attempts = r["attempts"]
            if r["deadline"] and now > r["deadline"] and new not in FINAL:
                new, message = "FAILED", f"budget exceeded ({message})" if message else "budget exceeded"
            elif new == "EXECUTING":
                attempts += 1
                if attempts > r["max_attempts"]:
                    new, message = "FAILED", f"retry limit reached ({r['max_attempts']} attempts)"
                    attempts -= 1
            sets = {"state": new, "attempts": attempts, "updated": now}
            for k in ("agent", "model", "skill", "pid", "log", "branch", "error"):
                if k in fields:
                    sets[k] = fields[k]
            if "result" in fields:
                sets["result"] = json.dumps(fields["result"]) if fields["result"] is not None else None
            self.db.execute("UPDATE tasks SET %s WHERE id = ?" % ", ".join(f"{k} = ?" for k in sets), [*sets.values(), tid])
            self._event(tid, new, message, data)
        return new

    def checkpoint(self, tid, label, commit_sha=None, data=None):
        with self.lock, self.db:
            if not self.db.execute("SELECT 1 FROM tasks WHERE id = ?", (tid,)).fetchone():
                raise KeyError(tid)
            self.db.execute("INSERT INTO checkpoints (task_id, ts, label, commit_sha, data) VALUES (?,?,?,?,?)",
                            (tid, time.time(), label, commit_sha, json.dumps(data) if data is not None else None))

    def note(self, tid, message, data=None):
        """Record an event without changing state (allowed on final tasks too, e.g. a pull request opened later)."""
        with self.lock, self.db:
            r = self.db.execute("SELECT state FROM tasks WHERE id = ?", (tid,)).fetchone()
            if not r:
                raise KeyError(tid)
            self._event(tid, r["state"], message, data)

    def audit(self, actor, action, target=None, status=None, client=None, detail=None):
        with self.lock, self.db:
            self.db.execute("INSERT INTO audit (ts, actor, client, action, target, status, detail) VALUES (?,?,?,?,?,?,?)",
                            (time.time(), str(actor)[:80], (client or "")[:80], str(action)[:120], (target or "")[:200],
                             status, (detail or "")[:300]))

    def audit_log(self, limit=200):
        return [dict(r) for r in self.db.execute("SELECT ts, actor, client, action, target, status, detail FROM audit "
                                                  "ORDER BY id DESC LIMIT ?", (int(limit),))]

    def cancel(self, tid, message="cancelled by the user"):
        return self.transition(tid, "CANCELLED", message)

    def recover(self, alive=lambda pid: False):
        """At start-up: tasks left in a running state whose process is gone go back to QUEUED (attempts left) or FAILED."""
        changed = []
        for t in self.list(limit=10000, states=sorted(ACTIVE)):
            if t["pid"] and alive(t["pid"]):
                continue
            left = t["attempts"] < t["max_attempts"]
            with self.lock, self.db:
                new = "QUEUED" if left else "FAILED"
                self.db.execute("UPDATE tasks SET state = ?, pid = NULL, updated = ? WHERE id = ?", (new, time.time(), t["id"]))
                self._event(t["id"], new, "interrupted by a restart; " + ("queued to resume" if left else "no attempts left"))
            changed.append((t["id"], new))
        return changed


def pid_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259   # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False
