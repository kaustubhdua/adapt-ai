"""Local UI backend (stdlib only). Binds 127.0.0.1 only.

  python tools/server.py [--port 8765]

Security model (it can start agent tasks, so it must not be reachable from other web pages):
  * listens on 127.0.0.1 only
  * every /api call needs the per-session token (served only inside index.html)
  * Host and Origin headers are checked (blocks DNS-rebinding / cross-site fetch)
  * repo paths are validated by agent.validate_repo (no home folder, drive roots, credential dirs)
"""
import argparse
import hashlib
import re
import glob
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common import AI_HOME, ROOT, load_config, ollama_url, installed_models
import router
import ctx
import skills
import panel
import queue
import auto
import taskstore

DIST = os.path.join(ROOT, "ui", "dist")
RUN = os.path.join(AI_HOME, "run")
TASKS = {}
LOCK = threading.Lock()
TOKEN = secrets.token_urlsafe(24)
PORT = 8765


# ---------------------------------------------------------------- remote UI (UI on Vercel, engine on this PC)
# Off unless ai/run/remote.json lists origins (scripts\remote.ps1 writes it). A request from an allowed origin must carry
# the long-lived remote token from ai/run/remote-token.txt; the local page keeps its per-start token. The Host check stays:
# the tunnel forwards with Host 127.0.0.1:<port>, so DNS rebinding still fails.
def remote_settings():
    """-> (allowed origins, {sha256(token): device name}). Remote access is off unless both exist.
    Devices come from ai/run/devices.json (scripts\\remote.ps1 -AddDevice, which stores only token hashes);
    the older single ai/run/remote-token.txt still works as the device "default"."""
    try:
        cfg = json.load(open(os.path.join(RUN, "remote.json"), encoding="utf-8-sig"))   # PowerShell 5.1 writes a BOM
    except (OSError, ValueError):
        return [], {}
    origins = [o.rstrip("/").lower() for o in cfg.get("origins", []) if isinstance(o, str) and o.startswith("https://")]
    devices = {}
    try:
        for d in json.load(open(os.path.join(RUN, "devices.json"), encoding="utf-8-sig")).get("devices", []):
            if re.fullmatch(r"[0-9a-f]{64}", str(d.get("sha256", ""))) and not d.get("revoked"):
                devices[d["sha256"]] = str(d.get("name") or "device")
    except (OSError, ValueError, AttributeError):
        pass
    try:
        tok = open(os.path.join(RUN, "remote-token.txt"), encoding="utf-8-sig").read().strip()
        if len(tok) >= 32:
            devices[hashlib.sha256(tok.encode()).hexdigest()] = "default"
    except OSError:
        pass
    return (origins, devices) if devices else ([], {})


def remote_device(token):
    """The device name a remote token belongs to, or None. Compares hashes in constant time."""
    if not token or len(token) < 32:
        return None
    h = hashlib.sha256(token.encode()).hexdigest()
    found = None
    for known, name in remote_settings()[1].items():
        if secrets.compare_digest(h, known):
            found = name
    return found


class RateLimit:
    """Token bucket per client: `rate` requests per minute with bursts up to `burst`. Remote clients only."""
    def __init__(self, rate, burst):
        self.rate, self.burst, self.b, self.lock = rate / 60.0, burst, {}, threading.Lock()

    def take(self, key, now=None):
        now = time.time() if now is None else now
        with self.lock:
            tokens, last = self.b.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens < 1:
                self.b[key] = (tokens, now)
                return int((1 - tokens) / self.rate) + 1     # seconds to wait
            self.b[key] = (tokens - 1, now)
            return 0


RATE_ALL = RateLimit(int(os.environ.get("KD_REMOTE_RATE", "240")), 60)        # every remote API call
RATE_WORK = RateLimit(int(os.environ.get("KD_REMOTE_TASK_RATE", "10")), 5)    # remote calls that start agents
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
        ".json": "application/json", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2"}


def safe_repo(path):
    import agent
    try:
        return agent.validate_repo(path)
    except SystemExit:
        raise ValueError("repo refused: must be a git repo with commits, not your home folder or a credentials folder")


def status():
    cfg = load_config()
    inst = installed_models(cfg)
    ready, cm, why = router.cloud_status(cfg=cfg)
    roles = {k: {"model": v, "installed": v in inst or v + ":latest" in inst} for k, v in cfg["roles"].items()}
    def free(d):
        import shutil
        return round(shutil.disk_usage(d).free / 2 ** 30, 1)
    return {"ollama": bool(inst) or _up(cfg), "models": [{"name": n, "gb": round(m["size"] / 2 ** 30, 2)} for n, m in inst.items()],
            "roles": roles, "cloud": {"ready": ready, "model": cm if ready else "", "why": why},
            "disk_free_gb": {d: free(d + ":\\") for d in ("C", "D", "E") if os.path.exists(d + ":\\")}}


def _up(cfg):
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(ollama_url(cfg) + "/api/version", timeout=2)
        return True
    except Exception:
        return False


def results():
    out = []
    for p in sorted(glob.glob(os.path.join(ROOT, "eval", "results", "*__r*.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        out.append({"model": d["model"], "repair": d["repair"], "ram_mb": d.get("ram_mb"), **d.get("summary", {}),
                    "tasks": {k: v["passed"] for k, v in d["tasks"].items()}})
    bench = os.path.join(ROOT, "eval", "results", "bench.json")
    return {"eval": out, "bench": json.load(open(bench, encoding="utf-8")) if os.path.exists(bench) else []}


def auto_choice(prompt, skill="", repo=None, agent=""):
    """Automatic skill/agent choice for the UI. skill: '' or 'auto' -> pick from the prompt; 'none' -> no skill; anything else is kept
    as typed. Always returns {skill, agent, task_type, reason, skills, agents} so the UI can show what was chosen and why."""
    try:
        p = auto.plan(prompt, repo)
    except Exception as e:      # never let routing break chat/task
        return {"skill": skill if skill not in ("", "auto", "none") else "", "agent": "", "task_type": "other", "skills": [], "agents": [],
                "reason": f"auto routing unavailable: {type(e).__name__}: {str(e)[:100]}", "auto": False}
    s = (skill or "").strip()
    chosen = p["skill"] if s in ("", "auto") else ("" if s == "none" else s)
    why = p["reason"] if s in ("", "auto") else f"skill '{s}' chosen by you; " + p["reason"].split("; agent:")[-1]
    return {"skill": chosen, "agent": p["agent"], "task_type": p["task_type"], "reason": why, "auto": s in ("", "auto"),
            "skills": [x["id"] for x in p["skills"]], "agents": [a["id"] for a in p["agents"][:5]]}


def _pub(c):
    return {k: c.get(k, "") for k in ("skill", "agent", "task_type", "reason")}


_STORE = {"s": None}


def store():
    if _STORE["s"] is None:
        _STORE["s"] = taskstore.Store()
    return _STORE["s"]


def _result_of(log):
    try:
        text = open(log, encoding="utf-8", errors="replace").read()
    except OSError:
        return None, ""
    for line in text.splitlines()[::-1]:
        if line.startswith("RESULT:"):
            try:
                return json.loads(line[7:]), text
            except ValueError:
                break
    return None, text


class _Pid:
    """Stand-in for a Popen object for an agent process that outlived a restart of this server."""
    def __init__(self, pid): self.pid = pid
    def wait(self):
        while taskstore.pid_alive(self.pid):
            time.sleep(5)
        return None
    def poll(self): return None if taskstore.pid_alive(self.pid) else 0


def reattach():
    """After a restart: keep watching agents that are still running, so their result is still recorded."""
    n = 0
    for t in store().list(limit=1000, states=sorted(taskstore.ACTIVE)):
        if t["pid"] and taskstore.pid_alive(t["pid"]) and t["id"] not in TASKS:
            p = _Pid(t["pid"])
            with LOCK:
                TASKS[t["id"]] = {"id": t["id"], "repo": t["repo"], "prompt": t["prompt"][:200], "proc": p, "log": t["log"], "started": t["created"]}
            threading.Thread(target=_watch, args=(t["id"], p, t["log"]), daemon=True).start()
            n += 1
    return n


def _watch(tid, proc, log):
    """Wait for the agent process, then record COMPLETED or FAILED with its result in the persistent store."""
    rc = proc.wait()
    res, _ = _result_of(log)
    st = store()
    try:
        if st.get(tid, events=False)["state"] in taskstore.FINAL:
            return                                  # cancelled meanwhile
        ok = bool(res and res.get("ok"))
        st.transition(tid, "COMPLETED" if ok else "FAILED", f"exit {rc}", result=res, pid=None,
                      branch=(res or {}).get("branch") or (res or {}).get("winner_branch"),
                      error=None if ok else ((res or {}).get("failure") or f"exit {rc}, no passing result"))
    except (KeyError, taskstore.TransitionError):
        pass


def _launch(tid, cmd, log, meta):
    f = open(log, "a", encoding="utf-8")
    # KD_LIVE_AGENT: auto.py copies the agent's output into this log as it runs, so the Tasks view can stream it
    p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=ROOT, env=dict(os.environ, KD_LIVE_AGENT="1"))
    store().transition(tid, "EXECUTING", "agent started", data={"cmd": os.path.basename(cmd[2])}, pid=p.pid, log=log,
                       agent=meta.get("agent"), skill=meta.get("skill"))
    with LOCK:
        TASKS[tid] = {"id": tid, "repo": meta["repo"], "prompt": meta["prompt"][:200], "proc": p, "log": log, "started": time.time()}
    threading.Thread(target=_watch, args=(tid, p, log), daemon=True).start()
    return p


def cancel_task(tid):
    t = store().get(tid, events=False)
    state = store().cancel(tid)                 # first, so the watcher sees CANCELLED rather than a failed exit
    if t["pid"] and taskstore.pid_alive(t["pid"]):
        auto.kill_tree(t["pid"])
    return {"id": tid, "state": state}


def open_pr(tid, body):
    """Push a finished task's branch and open a pull request for it. Needs GITHUB_TOKEN in the engine's environment.
    Refuses unfinished tasks, tasks without a branch, and protected branches (main, master, the remote default)."""
    import github_int
    t = store().get(tid, events=False)
    if t["state"] != "COMPLETED":
        raise ValueError(f"only completed tasks can become a pull request (this one is {t['state']})")
    res = t["result"] or {}
    branch = t["branch"] or res.get("branch") or res.get("integration_branch")
    if not branch:
        raise ValueError("this task has no branch to propose")
    repo = safe_repo(t["repo"])
    try:
        github_int.push(repo, branch)
        title = (str(body.get("title") or "").strip() or t["prompt"].strip().splitlines()[0])[:120]
        text = (f"Prepared by Adapt AI (task {tid}, agent {t['agent'] or t['kind']}).\n\n**Task:** {t['prompt'][:2000]}\n\n"
                f"**Tests after the change:** {'passed' if res.get('tests_passed') or (res.get('tests') or {}).get('passed') else 'not run or not passing'}\n\n"
                "Review the diff before merging; the platform never merges.")
        pr = github_int.create_pr(repo, branch, title, text, base=body.get("base") or None, draft=bool(body.get("draft", True)))
    except PermissionError as e:
        raise ValueError(str(e))
    except RuntimeError as e:
        raise ValueError(str(e))
    store().note(tid, "pull request opened", data=pr)
    return pr


def task_ci(tid):
    """GitHub Actions runs for a task's branch (after it was pushed). Read-only; works without a token on public repos."""
    import github_int
    t = store().get(tid, events=False)
    res = t["result"] or {}
    branch = t["branch"] or res.get("branch") or res.get("integration_branch")
    if not branch:
        return {"available": False, "reason": "this task has no branch"}
    repo = safe_repo(t["repo"])
    try:
        github_int.owner_repo(repo)
    except (ValueError, RuntimeError) as e:
        return {"available": False, "reason": str(e)}
    try:
        runs = github_int.checks(repo, branch)
    except RuntimeError as e:
        return {"available": False, "reason": str(e)[:200]}
    state = ("none" if not runs else "running" if runs[0]["status"] != "completed"
             else "passed" if runs[0]["conclusion"] == "success" else "failed")
    return {"available": True, "branch": branch, "state": state, "runs": runs[:5]}


def resume_task(tid):
    """Re-run a QUEUED task (for example one interrupted by a restart) under the same id; counts as a new attempt."""
    t = store().get(tid, events=False)
    if t["state"] != "QUEUED":
        raise ValueError(f"only queued tasks can be resumed (this one is {t['state']})")
    body = {"repo": t["repo"], "prompt": t["prompt"], "test": t["test"] or "", "skill": t["skill"] or "",
            "agent": "" if t["kind"] == "aider" else (t["agent"] or "auto")}
    return start_task(body, resume_id=tid)


BASE_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")


def safe_base(repo, base):
    """A commit or branch a session turn starts from (its previous turn's branch). Default HEAD. Must exist in the repo."""
    base = str(base or "").strip()
    if not base or base == "HEAD":
        return "HEAD"
    if not BASE_RX.match(base) or ".." in base:
        raise ValueError("base must be a branch name or commit")
    r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", base + "^{commit}"], cwd=repo, capture_output=True, text=True)
    if r.returncode:
        raise ValueError(f"base '{base}' is not in this repository (was its branch deleted?)")
    return base


def _base_args(body):
    b = body.get("_base") or "HEAD"
    return [] if b == "HEAD" else ["--base", b]


def task_branch(t):
    res = t.get("result") or {}
    return t.get("branch") or res.get("branch") or res.get("integration_branch") or ""


def keep_task(tid):
    """Merge a finished task's branch into the branch checked out in the user's repo: the 'Keep changes' button.
    Refuses when the repo has uncommitted tracked changes, and aborts cleanly on a conflict. Deletes nothing."""
    t = store().get(tid, events=False)
    if t["state"] not in ("COMPLETED", "FAILED", "CANCELLED"):
        raise ValueError(f"wait for the task to finish (it is {t['state']})")
    branch = task_branch(t)
    if not branch:
        raise ValueError("this task made no branch, so there is nothing to keep")
    repo = safe_repo(t["repo"])
    g = lambda *a: subprocess.run(["git", "-c", "core.autocrlf=false", *a], cwd=repo, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
    if g("status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise ValueError("your folder has uncommitted changes; commit or stash them first, then press Keep again")
    into = g("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if into == "HEAD":
        raise ValueError("your folder is not on a branch (detached HEAD); check out a branch first")
    ahead = g("rev-list", "--count", f"HEAD..{branch}").stdout.strip()
    if ahead in ("", "0"):
        return {"merged": False, "into": into, "message": f"{into} already has these changes"}
    ff = g("merge", "--ff-only", branch).returncode == 0
    if not ff:
        r = g("merge", "--no-ff", "--no-edit", branch)
        if r.returncode:
            g("merge", "--abort")
            raise ValueError("the change conflicts with your folder; nothing was merged. " + (r.stdout + r.stderr).strip()[-200:])
    head = g("rev-parse", "--short", "HEAD").stdout.strip()
    store().note(tid, f"kept: merged {branch} into {into} ({head})", data={"into": into, "head": head, "fast_forward": ff})
    return {"merged": True, "into": into, "head": head, "fast_forward": ff, "branch": branch}


def panel_members(cfg=None, max_members=3):
    """Who sits on the panel: the largest local model of each family (two sizes of one family add nothing), plus one
    hosted model through the gateway when any provider key is set. Strongest first; the strongest leads."""
    cfg = cfg or load_config()
    out = []
    try:
        tags = _http_json(ollama_url(cfg) + "/api/tags").get("models", [])
    except Exception:
        tags = []
    best = {}
    for t in tags:
        name = t.get("name", "")
        if "embed" in name:
            continue
        f = panel.family(name)
        if f not in best or t.get("size", 0) > best[f].get("size", 0):
            best[f] = t
    for f, t in best.items():
        out.append({"id": "local:" + t["name"], "model": t["name"], "family": f, "kind": "local",
                    "strength": round(t.get("size", 0) / 1e9, 2)})
    key = _gateway_key()
    if key:
        try:
            st = _http_json(f"http://127.0.0.1:{gateway_port()}/status", headers={"Authorization": "Bearer " + key})
            if any(pv.get("key_set") and not pv.get("local") and not pv.get("trains_on_prompts") and pv.get("state") == "ready"
                   for pv in st.get("providers", [])):      # same rule as the gateway: never a provider that trains on prompts
                out.append({"id": "hosted", "model": "hosted model", "family": "hosted", "kind": "hosted", "strength": 1000})
        except Exception:
            pass
    out.sort(key=lambda m: -m["strength"])
    return out[:max_members]


def _http_json(url, payload=None, headers=None, timeout=10):
    req = urllib.request.Request(url, data=None if payload is None else json.dumps(payload).encode(),
                                 method="GET" if payload is None else "POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
        return json.loads(r.read())


def panel_call(cfg):
    """call(member, messages) for panel.run: local members go to Ollama, the hosted member through the gateway."""
    def call(m, msgs):
        if m["kind"] == "local":
            j = _http_json(ollama_url(cfg) + "/api/chat", {"model": m["model"], "messages": msgs, "stream": False,
                           "keep_alive": "10m", "options": {"num_ctx": cfg["num_ctx"]["fast"], "temperature": 0.3}}, timeout=900)
            return j.get("message", {}).get("content", "")
        j = _http_json(f"http://127.0.0.1:{gateway_port()}/v1/chat/completions", {"model": "cloud", "messages": msgs},
                       headers={"Authorization": "Bearer " + _gateway_key(), "X-AI-Max-Wait": "60"}, timeout=300)
        real = j.get("model") or "hosted"
        m["model"], m["family"] = real, panel.family(real)      # the gateway picks the provider; record what answered
        return (j.get("choices") or [{}])[0].get("message", {}).get("content", "")
    return call


def start_task(body, resume_id=None):
    repo = safe_repo(body["repo"])
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required")
    body = dict(body, _base=safe_base(repo, body.get("base")))
    choice = auto_choice(prompt, str(body.get("skill") or ""), repo)
    split = split_plan(prompt, repo) if (body.get("agent") or "auto") in ("", "auto") and body.get("split", "auto") != "off" else None
    if split:                                    # several named modules with their own tests: one subtask each
        return _start_orchestrated_task(body, repo, prompt, split, resume_id)
    if (body.get("agent") or "") not in ("", "aider"):          # full automatic mode: auto.py picks agents and fails over; never merges
        return _start_auto_task(body, repo, prompt, choice, resume_id)
    tid = resume_id or store().create("aider", prompt, repo=repo, test=body.get("test") or None, agent="aider",
                                       skill=choice["skill"] or None, max_attempts=int(body.get("max_attempts", 3)))
    logdir = os.path.join(AI_HOME, "logs", "ui-tasks")
    os.makedirs(logdir, exist_ok=True)
    log = os.path.join(logdir, tid + ".log")
    cmd = [sys.executable, "-u", os.path.join(ROOT, "tools", "agent.py"), "--repo", repo, "--prompt", prompt] + _base_args(body)
    if body.get("test"):
        cmd += ["--test", body["test"]]
    for flag in ("hard", "cloud", "gateway"):
        if body.get(flag):
            cmd.append("--" + flag)
    if choice["skill"]:
        cmd += ["--skill", choice["skill"]] + (["--skill-budget", "2000"] if choice["auto"] else [])
    _launch(tid, cmd, log, {"repo": repo, "prompt": prompt, "agent": "aider", "skill": choice["skill"]})
    # this endpoint runs Aider (tools/agent.py); 'agent' says what runs, 'suggested_agent' what auto routing would rank first
    return {"id": tid, "skill": choice["skill"], "agent": "aider", "suggested_agent": choice["agent"], "task_type": choice["task_type"],
            "reason": choice["reason"], "auto": choice["auto"]}


def split_plan(prompt, repo):
    """The orchestrator's model-free plan when the task names several source files that have tests, else None."""
    try:
        import orchestrator
        p = orchestrator.plan_from_tests(prompt, repo)
        return p if p and len(p["subtasks"]) >= 2 else None
    except Exception:
        return None


def strong_model():
    """The model for multi-step builds: the configured strong tier (cloud only when a key is set and allowed)."""
    import router
    from common import installed_models
    try:
        d = router.route("build", hard=True, installed=installed_models())
    except Exception:
        return "auto"
    if not d.get("model"):
        return "auto"
    return "auto" if d.get("cloud") else "local-ollama:" + d["model"]


def _start_orchestrated_task(body, repo, prompt, split, resume_id=None):
    tid = resume_id or store().create("orchestrated", prompt, repo=repo, test=body.get("test") or None, agent="orchestrator",
                                       max_attempts=int(body.get("max_attempts", 1)))
    logdir = os.path.join(AI_HOME, "logs", "ui-tasks")
    os.makedirs(logdir, exist_ok=True)
    log = os.path.join(logdir, tid + ".log")
    model = str(body.get("model") or strong_model())
    timeout = int(body.get("subtask_timeout", 1500))
    cmd = [sys.executable, "-u", os.path.join(ROOT, "tools", "orchestrator.py"), "run", prompt, "--repo", repo, "--plan", "tests",
           "--parallel", "1", "--model", model, "--timeout", str(timeout), "--task-id", tid] + _base_args(body)
    if body.get("test"):
        cmd += ["--test", body["test"]]
    _launch(tid, cmd, log, {"repo": repo, "prompt": prompt, "agent": "orchestrator", "skill": None})
    subs = [{"id": s["id"], "files": s["files"], "depends_on": s["depends_on"]} for s in split["subtasks"]]
    return {"id": tid, "agent": "orchestrator", "mode": "split", "model": model, "subtasks": subs, "task_type": "feature",
            "reason": f"{len(subs)} named modules with their own tests: one subtask each, in dependency order", "auto": True}


def _start_auto_task(body, repo, prompt, choice, resume_id=None):
    tid = resume_id or store().create("auto", prompt, repo=repo, test=body.get("test") or None,
                                       agent=str(body.get("agent")), skill=choice["skill"] or None,
                                       max_attempts=int(body.get("max_attempts", 3)))
    logdir = os.path.join(AI_HOME, "logs", "ui-tasks")
    os.makedirs(logdir, exist_ok=True)
    log = os.path.join(logdir, tid + ".log")
    cmd = [sys.executable, "-u", os.path.join(ROOT, "tools", "auto.py"), "do", prompt, "--repo", repo,
           "--max-agents", str(int(body.get("max_agents", 3)))] + _base_args(body)
    if body.get("agent") != "auto":
        cmd += ["--agents", str(body["agent"]), "--max-agents", "1"]
    if body.get("test"):
        cmd += ["--test", body["test"]]
    _launch(tid, cmd, log, {"repo": repo, "prompt": prompt, "agent": str(body.get("agent")), "skill": choice["skill"]})
    return {"id": tid, "skill": choice["skill"], "agent": choice["agent"] if body.get("agent") == "auto" else str(body["agent"]),
            "task_type": choice["task_type"], "reason": choice["reason"], "auto": True,
            "failover": choice["agents"][:int(body.get("max_agents", 3))] if body.get("agent") == "auto" else [str(body["agent"])]}


def skills_api(path):
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    q, cat = (qs.get("q") or [""])[0], (qs.get("category") or [""])[0]
    rows = skills.list_skills(cat or None, q or None)
    return [{k: x[k] for k in ("id", "name", "description", "category", "plugin", "coding_relevant")} for x in rows][:500]


def skill_detail(sid, budget=2000):
    s = skills.resolve(sid)          # KeyError -> 404 in do_GET
    text = open(s["path"], encoding="utf-8", errors="replace").read()
    prompt, info = skills.build_prompt(s["id"], budget)
    return {"id": s["id"], "name": s["name"], "description": s["description"], "category": s["category"], "plugin": s["plugin"],
            "coding_relevant": s["coding_relevant"], "text": text, "prompt": prompt, "prompt_tokens": info["tokens"],
            "budget_tokens": budget, "trimmed": info["trimmed"], "scripts": s.get("scripts", []),
            "scripts_note": "has scripts (not executed)" if s.get("scripts") else ""}


def _devices_path():
    return os.path.join(RUN, "devices.json")


def _load_devices():
    try:
        return json.load(open(_devices_path(), encoding="utf-8-sig")).get("devices", [])
    except (OSError, ValueError, AttributeError):
        return []


def bench_api():
    """Agent comparison on identical tasks: every recorded bench run (pytest decided pass/fail), newest per agent+task+model."""
    import agent_registry, agents_bench
    tasks = {k: v["title"] for k, v in agents_bench.TASKS.items()}
    try:
        import agents_bench_heavy  # noqa: F401  (adds the multi-file tasks to TASKS)
        tasks = {k: v["title"] for k, v in agents_bench.TASKS.items()}
    except Exception:
        pass
    rows = []
    for path in agent_registry.BENCH:
        try:
            data = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for r in data.values():
            rows.append({k: r.get(k) for k in ("agent", "task", "model", "pass", "seconds", "timeout", "date")})
    return {"tasks": tasks, "runs": rows}


def settings_api():
    """What is configured, without any secret values: key presence only, device names only."""
    import gateway as G
    cfg = json.load(open(os.path.join(ROOT, "config", "providers.json"), encoding="utf-8"))
    provs = [{"name": p["name"], "key_env": p.get("key_env"), "key_set": bool(p.get("key_env") and os.environ.get(p["key_env"])),
              "keyless": bool(p.get("keyless")), "local": bool(p.get("local")), "trains_on_prompts": bool(p.get("trains_on_prompts"))}
             for p in cfg.get("providers", [])]
    origins, _ = remote_settings()
    try:
        allowed = json.load(open(os.path.join(RUN, "remote.json"), encoding="utf-8-sig")).get("origins", [])
    except (OSError, ValueError):
        allowed = []
    return {"providers": provs, "github_token": bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")),
            "remote": {"enabled": bool(origins), "allowed_origins": allowed,
                       "devices": [{"name": d.get("name"), "created": d.get("created"), "revoked": bool(d.get("revoked"))} for d in _load_devices()]},
            "limits": {"remote_per_minute": int(os.environ.get("KD_REMOTE_RATE", "240")),
                       "remote_task_starts_per_minute": int(os.environ.get("KD_REMOTE_TASK_RATE", "10"))},
            "protected_branches": os.environ.get("KD_PROTECTED_BRANCHES", "main,master"),
            "training_tiers_allowed": os.environ.get("AI_ALLOW_TRAINING_TIERS") == "1", "local_only": os.environ.get("AI_LOCAL_ONLY") == "1"}


def add_device(name):
    """A new device token, returned once and stored only as a hash. Local page only (the caller checks)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name or ""):
        raise ValueError("device name: letters, digits, - and _ only")
    tok = secrets.token_urlsafe(32)
    rows = [d for d in _load_devices() if d.get("name") != name]
    rows.append({"name": name, "sha256": hashlib.sha256(tok.encode()).hexdigest(), "created": time.strftime("%Y-%m-%d %H:%M")})
    os.makedirs(RUN, exist_ok=True)
    json.dump({"devices": rows}, open(_devices_path(), "w", encoding="utf-8"), indent=1)
    return {"name": name, "token": tok, "note": "shown once; only a hash is stored"}


def revoke_device(name):
    rows = _load_devices()
    if not any(d.get("name") == name for d in rows):
        raise KeyError(name)
    json.dump({"devices": [d for d in rows if d.get("name") != name]}, open(_devices_path(), "w", encoding="utf-8"), indent=1)
    return {"revoked": name}


MAX_VIEW = 200_000


def task_diff(tid):
    """The change a task made: git diff from its starting point to its branch (or integration branch)."""
    t = store().get(tid, events=False)
    res = t["result"] or {}
    branch = t["branch"] or res.get("branch") or res.get("integration_branch")
    if not branch:
        raise ValueError("this task has no branch yet")
    repo = safe_repo(t["repo"])
    base = res.get("before") or res.get("base") or res.get("reset_to")
    rng = f"{base}..{branch}" if base else f"HEAD...{branch}"
    r = subprocess.run(["git", "-c", "core.autocrlf=false", "diff", "--no-color", "--stat", "--patch", rng], cwd=repo,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise ValueError("git diff failed: " + r.stderr.strip()[:200])
    text = r.stdout
    return {"id": tid, "branch": branch, "range": rng, "truncated": len(text) > MAX_VIEW, "diff": text[:MAX_VIEW]}


def files_api(body):
    """Read-only browsing inside a repo: list a folder or read a file. Stays inside the repo (no '..', no symlink escape),
    hides .git and secret-looking files (same filter as code search), and caps file size."""
    import ctx
    repo = safe_repo(body["repo"])
    rel = str(body.get("path") or "").replace("\\", "/").strip("/")
    full = os.path.realpath(os.path.join(repo, rel))
    if os.path.commonpath([full, repo]) != repo:
        raise ValueError("path is outside the repository")
    parts = [x for x in rel.split("/") if x]
    if ".git" in parts or any(ctx.SKIP_FILE_RE.search(x) for x in parts):
        raise ValueError("that path is not shown (git internals or a secret-looking file)")
    if os.path.isdir(full):
        rows = []
        for e in sorted(os.scandir(full), key=lambda e: (not e.is_dir(), e.name.lower())):
            if e.name == ".git" or e.name in ctx.SKIP_DIRS or (not e.is_dir() and ctx.SKIP_FILE_RE.search(e.name)):
                continue
            rows.append({"name": e.name, "dir": e.is_dir(), "size": None if e.is_dir() else e.stat().st_size})
        return {"path": rel, "entries": rows[:2000]}
    if not os.path.isfile(full):
        raise KeyError(rel)
    size = os.path.getsize(full)
    with open(full, "rb") as f:
        raw = f.read(MAX_VIEW)
    if b"\0" in raw[:4096]:
        return {"path": rel, "binary": True, "size": size}
    return {"path": rel, "size": size, "truncated": size > MAX_VIEW, "text": raw.decode("utf-8", "replace")}


def intel_api(body):
    """Repository intelligence (tools/repo_intel.py) on a repo the safe_repo rules allow."""
    import repo_intel
    repo = safe_repo(body["repo"])
    op = body.get("op", "summary")
    if op == "hotspots":
        return repo_intel.hotspots(repo, int(body.get("days", 180)))
    intel = repo_intel.build(repo)
    if op == "summary":
        return repo_intel.summary(intel)
    if op == "find":
        return repo_intel.find(intel, str(body["symbol"]))
    if op == "impact":
        return repo_intel.impact(intel, [str(f) for f in body.get("files", [])])
    if op == "endpoints":
        return repo_intel.endpoints(intel)
    if op == "tests":
        return repo_intel.tests(intel)
    raise ValueError("op must be summary, find, impact, endpoints, tests or hotspots")


_MODELS_CACHE = {"t": 0, "v": None}


def models_api(fresh=False):
    """Usable providers and their model lists (cached 10 min), plus the recorded probe evidence per model."""
    import model_registry
    if fresh or not _MODELS_CACHE["v"] or time.time() - _MODELS_CACHE["t"] > 600:
        _MODELS_CACHE.update(t=time.time(), v=model_registry.list_models())
    return {"providers": _MODELS_CACHE["v"], "probes": model_registry.status()}


_AGENTS_CACHE = {"t": 0, "v": None}


def agents_api(fresh=False):
    """Evidence-based status from tools/agent_registry.py (installed -> configured -> connected -> operational -> tested)."""
    import agent_registry
    if fresh or not _AGENTS_CACHE["v"] or time.time() - _AGENTS_CACHE["t"] > 30:
        st = agent_registry.status()
        try:
            notes = {a["id"]: a for a in json.load(open(os.path.join(ROOT, "config", "agents.json"), encoding="utf-8")).get("agents", [])}
        except (OSError, ValueError):
            notes = {}
        for r in st["agents"]:
            r["style"] = notes.get(r["id"], {}).get("style", "")
        _AGENTS_CACHE.update(t=time.time(), v=st)
    return _AGENTS_CACHE["v"]


def gateway_port():
    return os.environ.get("AI_GATEWAY_PORT", "8787")


def _gateway_key():
    try:
        return open(os.path.join(AI_HOME, "run", "gateway-key.txt")).read().strip()
    except OSError:
        return ""


def gateway_status():
    """Status of tools/gateway.py (provider states, cooldown timers, budget). {'up': False} if it is not running."""
    key = _gateway_key()
    if not key:
        return {"up": False}
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{gateway_port()}/status", headers={"Authorization": "Bearer " + key})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3) as r:
            return {"up": True, **json.load(r)}
    except Exception:
        return {"up": False}


def start_work(body):
    lines = [l.strip() for l in (body.get("queue") or "").splitlines() if l.strip() and not l.strip().startswith("#")]
    if not lines:
        raise ValueError("add at least one task line: <repo> | <what to do> | <test command>")
    for l in lines:
        safe_repo(l.split(" | ")[0].strip())          # same repo checks as single tasks
    tid = "q" + time.strftime("%Y%m%d-%H%M%S")
    logdir = os.path.join(AI_HOME, "logs", "ui-tasks")
    os.makedirs(logdir, exist_ok=True)
    qf = os.path.join(logdir, tid + ".queue.txt")
    open(qf, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    log = os.path.join(logdir, tid + ".log")
    cmd = [sys.executable, "-u", os.path.join(ROOT, "tools", "work.py"), "--queue", qf,
           "--max-tasks", str(int(body.get("max_tasks", 10))), "--max-minutes", str(float(body.get("max_minutes", 120)))]
    if body.get("gateway"):
        cmd.append("--gateway")
    skill, agent = str(body.get("skill") or ""), str(body.get("agent") or "")
    cmd += ["--skill", skill or "auto"] + (["--agent", agent] if agent else [])
    choices = []
    for l in lines:
        parts = [x.strip() for x in l.split(" | ")]
        if len(parts) >= 2:
            c = auto_choice(parts[1], skill, parts[0])
            choices.append({"repo": parts[0], "prompt": parts[1][:80], "skill": c["skill"], "agent": _queue_agent(agent, c), "task_type": c["task_type"], "reason": c["reason"]})
    f = open(log, "w", encoding="utf-8")
    p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=ROOT)
    with LOCK:
        TASKS[tid] = {"id": tid, "repo": "(queue)", "prompt": f"{len(lines)} queued task(s)", "proc": p, "log": log, "started": time.time()}
    first = choices[0] if choices else {"skill": "", "agent": "", "task_type": "other", "reason": ""}
    return {"id": tid, "skill": first["skill"], "agent": first["agent"], "task_type": first["task_type"], "reason": first["reason"], "choices": choices}


def _queue_agent(agent, c):
    """What actually runs: aider (default / explicit), the named agent, or for 'auto' the ranked failover list head."""
    return "aider" if agent in ("", "aider") else (c["agent"] if agent == "auto" else agent)


def mcp_api():
    """Read-only: name, type, status of each entry in config/mcp.json. Never commands, args, env or URLs."""
    try:
        d = json.load(open(os.path.join(ROOT, "config", "mcp.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for name, e in sorted((d.get("servers") or d.get("mcpServers") or {}).items()):
        e = e if isinstance(e, dict) else {}
        disabled = e.get("disabled") is True or e.get("enabled") is False
        out.append({"name": name, "type": e.get("type", "stdio"), "status": "disabled" if disabled else "configured"})
    return out


def task_view(tid):
    """A task with its log tail, result, persisted state and history; works after a restart too."""
    t = TASKS.get(tid)
    try:
        rec = store().get(tid)
    except KeyError:
        rec = None
    if not t and not rec:
        raise KeyError(tid)
    log = (t or {}).get("log") or (rec or {}).get("log") or ""
    result, text = _result_of(log) if log else (None, "")
    running = bool(t and t["proc"].poll() is None) or bool(rec and rec["pid"] and taskstore.pid_alive(rec["pid"]))
    return {"id": tid, "repo": (rec or t)["repo"], "prompt": (rec or t)["prompt"], "running": running,
            "exit": t["proc"].poll() if t else None, "log": text[-12000:], "result": result or (rec or {}).get("result"),
            "state": rec["state"] if rec else None, "attempts": rec["attempts"] if rec else None,
            "events": rec["events"] if rec else [], "checkpoints": rec["checkpoints"] if rec else []}


def tasks_api():
    rows = store().list(limit=200)
    return [{"id": r["id"], "kind": r["kind"], "prompt": r["prompt"][:200], "repo": r["repo"], "state": r["state"],
             "agent": r["agent"], "attempts": r["attempts"], "max_attempts": r["max_attempts"], "created": r["created"],
             "updated": r["updated"], "error": r["error"],
             "running": bool(r["pid"]) and r["state"] not in taskstore.FINAL and taskstore.pid_alive(r["pid"])} for r in rows]


# ---------------------------------------------------------------- assistant (OpenJarvis, one-to-one conversation)
JARVIS_PORT = int(os.environ.get("KD_JARVIS_PORT", "8010"))
JARVIS_HOME = os.path.join(AI_HOME, "agents", "home", "openjarvis")
JARVIS_EXE = os.path.join(AI_HOME, "venv-jarvis", "Scripts", "jarvis.exe")
JARVIS = {"proc": None}


def _jarvis_up():
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            f"http://127.0.0.1:{JARVIS_PORT}/v1/models", timeout=3).read()
        return True
    except Exception:
        return False


def jarvis_status():
    return {"installed": os.path.exists(JARVIS_EXE), "running": _jarvis_up(), "port": JARVIS_PORT,
            "config": os.path.join(JARVIS_HOME, ".openjarvis", "config.toml")}


JARVIS_CONFIG = """# OpenJarvis for the KD AI platform: one-to-one assistant on local Ollama. Written by tools/server.py.
[engine]
default = "ollama"

[engine.ollama]
host = "http://127.0.0.1:11434"

[intelligence]
default_model = "qwen2.5-coder:7b"
fallback_model = "llama3.2:1b"
temperature = 0.4
max_tokens = 1024

[agent]
default_agent = "simple"
max_turns = 6
context_from_memory = true

[tools.storage]
default_backend = "sqlite"

[memory]
enabled = true
backend = "local"
max_facts = 1000

[tools.mcp]
enabled = false

[server]
host = "127.0.0.1"
port = {port}
agent = "simple"

[learning]
enabled = false

[telemetry]
enabled = false

# External usage analytics (PostHog) default to ON in OpenJarvis 1.0.4; off here.
[analytics]
enabled = false
"""


def jarvis_config():
    """Write the OpenJarvis config once (never overwrites the owner's edits). Analytics stay off."""
    path = os.path.join(JARVIS_HOME, ".openjarvis", "config.toml")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w", encoding="utf-8").write(JARVIS_CONFIG.replace("{port}", str(JARVIS_PORT)))
    return path


def jarvis_start(wait=90):
    """Start `jarvis serve` (OpenAI-compatible, loopback only, analytics off in its config) if it is not running."""
    if _jarvis_up():
        return True
    if not os.path.exists(JARVIS_EXE):
        raise ValueError("OpenJarvis is not installed (ai/venv-jarvis)")
    jarvis_config()
    env = dict(os.environ, HOME=JARVIS_HOME, USERPROFILE=JARVIS_HOME, DO_NOT_TRACK="1", PYTHONIOENCODING="utf-8",
               NO_PROXY="127.0.0.1,localhost")
    log = open(os.path.join(AI_HOME, "logs", "jarvis.log"), "a", encoding="utf-8")
    JARVIS["proc"] = subprocess.Popen([JARVIS_EXE, "serve", "--host", "127.0.0.1", "--port", str(JARVIS_PORT)],
                                      cwd=JARVIS_HOME, env=env, stdout=log, stderr=subprocess.STDOUT,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(wait):
        if _jarvis_up():
            return True
        if JARVIS["proc"].poll() is not None:
            raise RuntimeError("OpenJarvis exited at start; see ai/logs/jarvis.log")
        time.sleep(1)
    raise RuntimeError("OpenJarvis did not answer in time; see ai/logs/jarvis.log")


def jarvis_chat(body):
    msgs = [m for m in (body.get("messages") or []) if isinstance(m, dict) and m.get("role") in ("user", "assistant", "system")]
    if not msgs or not str(msgs[-1].get("content") or "").strip():
        raise ValueError("messages with a final user message are required")
    jarvis_start()
    payload = {"model": body.get("model") or "qwen2.5-coder:7b", "messages": msgs[-20:], "stream": False}
    req = urllib.request.Request(f"http://127.0.0.1:{JARVIS_PORT}/v1/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    r = json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=900).read())
    msg = ((r.get("choices") or [{}])[0].get("message") or {})
    return {"reply": msg.get("content") or "", "model": r.get("model", payload["model"]), "seconds": round(time.time() - t0, 1)}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    # -- helpers
    def _via_tunnel(self):
        # Cloudflare (and most proxies) add these; a request that came through the tunnel is never treated as local,
        # because the local page carries the per-start token and must not be served to the internet.
        return any(self.headers.get(k) for k in ("Cf-Ray", "Cf-Connecting-Ip", "X-Forwarded-For", "Forwarded"))

    def _remote_origin(self):
        org = (self.headers.get("Origin") or "").rstrip("/").lower()
        origins, _ = remote_settings()
        return org if org and org in origins else ""

    def _cors(self):
        org = self._remote_origin()
        if org:
            self.send_header("Access-Control-Allow-Origin", org)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Expose-Headers", "Content-Type")

    def do_OPTIONS(self):
        host_ok = (self.headers.get("Host") or "").lower() in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
        if not (host_ok and self._remote_origin()):
            self.send_response(403); self.send_header("Content-Length", "0"); self.end_headers(); return
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-AI-Token")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _audit(self, code):
        """Record mutating calls and refused requests (method, path, who, result). No bodies or tokens are stored."""
        if not (self.command == "POST" or code in (401, 403, 429)):
            return
        if self.path.split("?")[0] in ("/api/auto/plan", "/api/search", "/api/files", "/api/intel"):
            return   # read-only POSTs
        try:
            who = getattr(self, "device", None) or ("remote?" if self.headers.get("Origin") and self._remote_origin() else "local")
            store().audit(who, f"{self.command} {self.path.split('?')[0]}", status=code,
                          client=self.headers.get("Cf-Connecting-Ip") or self.client_address[0],
                          detail=self.headers.get("Origin") or "")
        except Exception:
            pass   # auditing must never break a request

    def _send(self, code, body, ctype="application/json", extra=None):
        self._audit(code)
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return False
        org = self.headers.get("Origin")
        return org is None or org in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}") or bool(self._remote_origin())

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _guard(self):
        if not self._host_ok():
            self._send(403, {"error": "bad host/origin"})
            return False
        if self._via_tunnel() and not self._remote_origin():
            self._send(403, {"error": "remote requests need an allowed origin (scripts\\remote.ps1 -Origin)"})
            return False
        if self.path.startswith("/api/"):
            if self._remote_origin():
                self.device = remote_device(self.headers.get("X-AI-Token") or "")
                ok = bool(self.device)
            else:
                ok = secrets.compare_digest(self.headers.get("X-AI-Token") or "", TOKEN)
            if not ok:
                self._send(401, {"error": "missing or wrong token"})
                return False
            if self._remote_origin():
                key = self.device + "|" + (self.headers.get("Cf-Connecting-Ip") or self.client_address[0])
                wait = RATE_ALL.take(key)
                if not wait and self.command == "POST" and re.match(r"^/api/(task|work|chat|assistant)(/|$)", self.path):
                    wait = RATE_WORK.take(key)
                if wait:
                    self._send(429, {"error": "too many requests from this device; slow down"}, extra={"Retry-After": str(wait)})
                    return False
        elif self._remote_origin():
            self._send(403, {"error": "the remote UI only uses /api"})
            return False
        return True

    # -- routes
    def do_GET(self):
        if not self._guard():
            return
        p = self.path.split("?")[0]
        try:
            if p == "/api/status":
                return self._send(200, status())
            if p == "/api/results":
                return self._send(200, results())
            if p == "/api/skills":
                return self._send(200, skills_api(self.path))
            if p.startswith("/api/skills/"):
                return self._send(200, skill_detail(urllib.parse.unquote(p[len("/api/skills/"):])))
            if p == "/api/models":
                return self._send(200, models_api(fresh="fresh=1" in self.path))
            if p == "/api/agents":
                return self._send(200, agents_api(fresh="fresh=1" in self.path))
            if p == "/api/mcp":
                return self._send(200, mcp_api())
            if p == "/api/gateway":
                return self._send(200, gateway_status())
            if p == "/api/assistant":
                return self._send(200, jarvis_status())
            if p == "/api/tasks":
                return self._send(200, tasks_api())
            if p == "/api/bench":
                return self._send(200, bench_api())
            if p == "/api/settings":
                return self._send(200, settings_api())
            if p == "/api/audit":
                return self._send(200, store().audit_log())
            if p.startswith("/api/task/") and p.endswith("/diff"):
                return self._send(200, task_diff(p.split("/")[3]))
            if p.startswith("/api/task/") and p.endswith("/ci"):
                return self._send(200, task_ci(p.split("/")[3]))
            if p.startswith("/api/task/") and p.endswith("/stream"):
                return self._stream_task(p.split("/")[3])
            if p.startswith("/api/task/"):
                return self._send(200, task_view(p.rsplit("/", 1)[1]))
        except KeyError:
            return self._send(404, {"error": "not found"})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._static(p)

    def _static(self, p):
        rel = "index.html" if p in ("/", "") else p.lstrip("/")
        full = os.path.realpath(os.path.join(DIST, rel))
        if not full.startswith(os.path.realpath(DIST)) or not os.path.isfile(full):
            full = os.path.join(DIST, "index.html")
        if not os.path.isfile(full):
            return self._send(200, b"UI not built yet. Run scripts\\build-ui.ps1", "text/plain")
        data = open(full, "rb").read()
        if full.endswith("index.html"):
            data = data.replace(b"__AI_TOKEN__", TOKEN.encode())
        self._send(200, data, MIME.get(os.path.splitext(full)[1], "application/octet-stream"))

    def do_POST(self):
        if not self._guard():
            return
        try:
            body, p = self._body(), self.path
            if p == "/api/chat":
                return self._chat(body)
            if p == "/api/panel":
                return self._panel(body)
            if p == "/api/task":
                return self._send(200, start_task(body))
            if p == "/api/assistant":
                return self._send(200, jarvis_chat(body))
            if p.startswith("/api/task/") and p.endswith("/cancel"):
                return self._send(200, cancel_task(p.split("/")[3]))
            if p.startswith("/api/task/") and p.endswith("/resume"):
                return self._send(200, resume_task(p.split("/")[3]))
            if p.startswith("/api/task/") and p.endswith("/keep"):
                return self._send(200, keep_task(p.split("/")[3]))
            if p.startswith("/api/task/") and p.endswith("/pr"):
                return self._send(200, open_pr(p.split("/")[3], body))
            if p == "/api/work":
                return self._send(200, start_work(body))
            if p == "/api/auto/plan":
                if not (body.get("prompt") or "").strip():
                    raise ValueError("prompt is required")
                prepo = safe_repo(body["repo"]) if body.get("repo") else None
                out = auto.plan(str(body["prompt"]), prepo)
                sp = split_plan(str(body["prompt"]), prepo) if prepo else None
                if sp:
                    out["split"] = [{"id": s["id"], "files": s["files"], "depends_on": s["depends_on"]} for s in sp["subtasks"]]
                return self._send(200, out)
            if p in ("/api/devices", "/api/devices/revoke"):
                if self._remote_origin() or self._via_tunnel():
                    return self._send(403, {"error": "devices can only be managed from the engine's own page on this PC"})
                return self._send(200, add_device(str(body.get("name") or "")) if p == "/api/devices" else revoke_device(str(body.get("name") or "")))
            if p == "/api/terminal":
                if self._remote_origin() or self._via_tunnel():
                    return self._send(403, {"error": "the terminal is only available on the engine's own page on this PC"})
                import terminal
                try:
                    return self._send(200, terminal.run(safe_repo(body["repo"]), str(body.get("cmd") or ""),
                                                        confirm=bool(body.get("confirm")), timeout=int(body.get("timeout", 120))))
                except PermissionError as e:
                    return self._send(403, {"error": str(e)})
                except ValueError as e:
                    return self._send(400, {"error": str(e), "needs_confirm": "confirm" in str(e)})
            if p == "/api/files":
                return self._send(200, files_api(body))
            if p == "/api/intel":
                return self._send(200, intel_api(body))
            if p == "/api/search":
                return self._send(200, ctx.search(safe_repo(body["repo"]), body["q"], k=int(body.get("k", 5))))
            if p == "/api/index":
                ctx.build_index(safe_repo(body["repo"]), verbose=False)
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
        except KeyError as e:
            self._send(404, {"error": f"not found: {e}"})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def _chat_gateway(self, msgs, used, choice=None):
        """Chat through tools/gateway.py (free providers, auto-switching). Translates its SSE stream to our NDJSON events."""
        key = _gateway_key()
        if not key:
            return self._send(503, {"error": "gateway is not running: start it with scripts\\ai.ps1 gateway"})
        req = urllib.request.Request(f"http://127.0.0.1:{gateway_port()}/v1/chat/completions", method="POST",
                                     data=json.dumps({"model": "auto", "messages": msgs, "stream": True}).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                                              "X-AI-Max-Wait": "30"})
        t0 = time.time()
        try:
            r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3600)
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error", {}).get("message", f"HTTP {e.code}")
            except Exception:
                msg = f"HTTP {e.code}"
            return self._send(e.code if e.code in (401, 429, 502, 503) else 502, {"error": msg})
        except Exception as e:
            return self._send(503, {"error": f"gateway unreachable: {e}"})
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        prov, model = r.headers.get("X-AI-Provider", "?"), r.headers.get("X-AI-Model", "?")
        self.wfile.write((json.dumps({"route": {"tier": "gateway", "model": f"{prov} / {model}", "provider": prov}, "context_files": used, "auto": choice, **_pub(choice)}) + "\n").encode())
        self.wfile.flush()
        n = 0
        try:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    j = json.loads(data)
                    delta = (j.get("choices") or [{}])[0].get("delta", {}).get("content") or ""
                except Exception:
                    continue
                if delta:
                    if n == 0:
                        t0 = time.time()   # speed is measured from the first token, not from model load / queue wait
                    n += 1
                    self.wfile.write((json.dumps({"delta": delta}) + "\n").encode())
                    self.wfile.flush()
            el = max(time.time() - t0, 0.001)
            self.wfile.write((json.dumps({"delta": "", "done": True, "tokens": n, "tps": round((n - 1) / el, 2) if n > 1 else 0}) + "\n").encode())
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.wfile.write((json.dumps({"error": str(e)}) + "\n").encode())
        finally:
            r.close()

    def _stream_task(self, tid, poll=0.5, max_seconds=4 * 3600):
        """NDJSON stream of a task: {"state"} when it changes, {"log"} for new output, {"done"} at the end.
        Works for tasks started before a restart (it reads the stored log path and state)."""
        rec = store().get(tid, events=False)            # KeyError -> 404
        log = rec["log"] or (TASKS.get(tid) or {}).get("log") or ""
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        pos, state, t0, beat = 0, None, time.time(), time.time()
        try:
            while True:
                rec = store().get(tid, events=False)
                if rec["state"] != state:
                    state = rec["state"]
                    self.wfile.write((json.dumps({"state": state, "attempts": rec["attempts"]}) + "\n").encode())
                    beat = time.time()
                if log and os.path.exists(log):
                    with open(log, "rb") as f:
                        f.seek(pos)
                        chunk = f.read(64000)
                    if chunk:
                        pos += len(chunk)
                        self.wfile.write((json.dumps({"log": chunk.decode("utf-8", "replace")}) + "\n").encode())
                        beat = time.time()
                if time.time() - beat > 15:          # the model can think for minutes in silence: keep the connection alive
                    self.wfile.write(b'{"ping": true}\n')
                    beat = time.time()
                self.wfile.flush()
                if state in taskstore.FINAL and not (log and os.path.exists(log) and os.path.getsize(log) > pos):
                    break
                if time.time() - t0 > max_seconds:
                    break
                time.sleep(poll)
            self.wfile.write((json.dumps({"done": True, "state": state}) + "\n").encode())
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _panel(self, body):
        """Several models answer, challenge each other, and one answer comes back with how sure it is. NDJSON events."""
        cfg = load_config()
        question = str(body.get("question") or "").strip()
        if not question:
            return self._send(400, {"error": "question is required"})
        members = panel_members(cfg, int(body.get("max_members") or 3))
        if not members:
            return self._send(503, {"error": "no model is available: start Ollama or set a provider key"})
        context, used = "", []
        if body.get("repo"):
            hits = ctx.search(safe_repo(body["repo"]), question, k=3, cfg=cfg)
            used = [h["file"] for h in hits]
            context = "\n\n".join(f"// {h['file']}:{h['line']}\n{h['snippet']}" for h in hits)
        events = queue.Queue()
        budget = max(60, min(int(body.get("budget_s") or 600), 1800))
        threading.Thread(target=lambda: events.put({"stage": "_end", "result": panel.run(
            question, members, panel_call(cfg), events.put, context=context, budget_s=budget)}), daemon=True).start()
        self._audit(200)
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write((json.dumps({"stage": "start", "context_files": used, "budget_s": budget}) + "\n").encode())
            self.wfile.flush()
            while True:
                try:
                    ev = events.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b'{"ping": true}\n')     # local models think in silence for a minute or more
                    self.wfile.flush()
                    continue
                if ev.get("stage") == "_end":
                    break
                self.wfile.write((json.dumps(ev) + "\n").encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _chat(self, body):
        cfg = load_config()
        msgs = body.get("messages") or []
        last = next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "")
        model = body.get("model") or "auto"
        d = router.route(last, hard=bool(body.get("hard")), force_model=None if model == "auto" else model, cfg=cfg)
        if d["cloud"] and body.get("via") != "gateway":
            return self._send(400, {"error": "cloud routing is for the agent (scripts\\ai.ps1 task); chat stays local"})
        used = []
        if body.get("repo") and body.get("use_context"):
            hits = ctx.search(safe_repo(body["repo"]), last, k=3, cfg=cfg)
            used = [h["file"] for h in hits]
            ctxt = "\n\n".join(f"// {h['file']}:{h['line']}\n{h['snippet']}" for h in hits)
            msgs = [{"role": "system", "content": "Relevant code from the user's repo (retrieved locally):\n" + ctxt}] + msgs
        choice = auto_choice(last, str(body.get("skill") or ""), None)
        if choice["skill"]:
            try:
                msgs = [{"role": "system", "content": skills.load(choice["skill"], 2000 if choice["auto"] else None)}] + msgs
            except KeyError:
                return self._send(400, {"error": "unknown skill: " + choice["skill"]})
        if body.get("via") == "gateway":
            return self._chat_gateway(msgs, used, choice)
        req = urllib.request.Request(ollama_url(cfg) + "/api/chat", method="POST",
                                     data=json.dumps({"model": d["model"], "messages": msgs, "stream": True, "keep_alive": "10m",
                                                      "options": {"num_ctx": cfg["num_ctx"]["fast"], "temperature": 0.2}}).encode(),
                                     headers={"Content-Type": "application/json"})
        self._audit(200)
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write((json.dumps({"route": d, "context_files": used, "auto": choice, **_pub(choice)}) + "\n").encode())
        self.wfile.flush()
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3600) as r:
                for line in r:
                    j = json.loads(line)
                    out = {"delta": j.get("message", {}).get("content", "")}
                    if j.get("done"):
                        out["done"] = True
                        out["tps"] = round(j.get("eval_count", 0) / (j.get("eval_duration", 1) / 1e9), 2)
                        out["tokens"] = j.get("eval_count", 0)
                    self.wfile.write((json.dumps(out) + "\n").encode())
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.wfile.write((json.dumps({"error": str(e)}) + "\n").encode())


def main():
    global PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    PORT = a.port
    os.makedirs(RUN, exist_ok=True)
    for tid, new in store().recover(alive=taskstore.pid_alive):
        print(f"task {tid}: interrupted by a restart -> {new}", flush=True)
    if reattach():
        print("still-running agent tasks re-attached", flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    with open(os.path.join(RUN, "ui-url.txt"), "w") as f:
        f.write(f"http://127.0.0.1:{PORT}/\n")
    print(f"UI on http://127.0.0.1:{PORT}/  (local only)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
