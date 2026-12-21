"""Measured bench for the coding agents: 3 tiny tasks, same prompt for everyone, success = the repo's own tests pass.

  python tools/agents_bench.py list-tasks
  python tools/agents_bench.py run <id> [<id> ...] [--model local-ollama:qwen2.5-coder:7b] [--timeout 600] [--tasks 1,2,3]
  python tools/agents_bench.py run --all-wired            # every agent whose config/agents.json 'wired' starts with 'verified'
  python tools/agents_bench.py report                     # rewrite docs/AGENT-BENCH.md + score/bench_date in config/agents.json

Each (agent, task) gets a fresh throwaway git repo under <AI_HOME>\\tmp\\bench, the agent is launched through
tools/agents.py in its non-interactive mode with the prompt, and AFTER it exits (or the timeout kills it) the bench re-runs
the repo's pytest itself. The agent's own claim of success is never used. Runs are strictly sequential (shared CPU).
Results are appended to <AI_HOME>\\tmp\\bench\\results.json, so a crashed or interrupted bench resumes with `run`.
"""
import argparse, json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["KD_NO_MCP"] = "1"   # the bench measures the bare agent; MCP tool schemas would swamp a small local model
import agents as A  # noqa: E402
from common import AI_HOME  # noqa: E402

ROOT = os.path.dirname(HERE)
BENCH = os.path.join(AI_HOME, "tmp", "bench")
RESULTS = os.path.join(BENCH, "results.json")
PYBIN = os.path.join(A.AGENTS, "venv-bench", "Scripts")        # python + pytest from PyPI, put first on PATH for every agent
DEFAULT_MODEL = "local-ollama:qwen2.5-coder:7b"

TASKS = {
    "1": {
        "title": "fix a one-line bug",
        "files": {
            "calc.py": "def add(a, b):\n    return a - b\n",
            "test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n",
        },
        "prompt": "The test in test_calc.py fails. Fix the bug in calc.py so that `python -m pytest -q` passes. "
                  "Edit the file directly; do not change the test.",
    },
    "2": {
        "title": "add a function with a given signature",
        "files": {
            "textutil.py": "def shout(s: str) -> str:\n    return s.upper() + '!'\n",
            "test_textutil.py": "from textutil import slugify, shout\n\n\ndef test_slugify():\n    assert slugify('Hello World') == 'hello-world'\n"
                                "    assert slugify('  A  B ') == 'a-b'\n\n\ndef test_shout():\n    assert shout('hi') == 'HI!'\n",
        },
        "prompt": "Add a function `slugify(s: str) -> str` to textutil.py: lowercase the text, trim it, and join its words with a single '-'. "
                  "Make `python -m pytest -q` pass. Edit textutil.py directly; do not change the tests.",
    },
    "3": {
        "title": "rename a function across two files",
        "files": {
            "pricing.py": "def compute_total(items):\n    return sum(price * qty for price, qty in items)\n",
            "report.py": "from pricing import compute_total\n\n\ndef summary(items):\n    return f'total={compute_total(items)}'\n",
            "test_report.py": "from pricing import calculate_total\nfrom report import summary\n\n\ndef test_calculate_total():\n"
                              "    assert calculate_total([(2, 3), (1, 4)]) == 10\n\n\ndef test_summary():\n    assert summary([(2, 3)]) == 'total=6'\n",
        },
        "prompt": "Rename the function `compute_total` to `calculate_total` everywhere in this repo (pricing.py and report.py). "
                  "Make `python -m pytest -q` pass. Edit the source files directly; do not change the tests.",
        "also": lambda repo: "compute_total" not in open(os.path.join(repo, "pricing.py"), encoding="utf-8").read()
                             + open(os.path.join(repo, "report.py"), encoding="utf-8").read(),
    },
}


def sh(*cmd, cwd, timeout=60, env=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, env=env)


def make_repo(agent, tid):
    repo = os.path.join(BENCH, f"{agent}-t{tid}-{time.strftime('%H%M%S')}")
    shutil.rmtree(repo, ignore_errors=True)
    os.makedirs(repo)
    for name, text in TASKS[tid]["files"].items():
        open(os.path.join(repo, name), "w", encoding="utf-8", newline="\n").write(text)
    sh("git", "init", "-q", cwd=repo)
    sh("git", "-c", "user.name=bench", "-c", "user.email=bench@local", "add", "-A", cwd=repo)
    sh("git", "-c", "user.name=bench", "-c", "user.email=bench@local", "commit", "-qm", "start", cwd=repo)
    return repo


def verify(repo, tid):
    """Independent check: run pytest ourselves (and a task-specific condition for task 3)."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = sh(os.path.join(PYBIN, "python.exe"), "-m", "pytest", "-q", "-p", "no:cacheprovider", cwd=repo, env=env)
    ok = r.returncode == 0
    extra = TASKS[tid].get("also")
    if ok and extra:
        ok = bool(extra(repo))
    return ok, (r.stdout or "")[-300:].strip().replace("\n", " | ")


def changed_files(repo):
    r = sh("git", "status", "--porcelain", cwd=repo)
    return [l[3:] for l in r.stdout.splitlines()]


def load():
    return json.load(open(RESULTS, encoding="utf-8")) if os.path.exists(RESULTS) else {}


def save(res):
    os.makedirs(BENCH, exist_ok=True)
    json.dump(res, open(RESULTS, "w", encoding="utf-8"), indent=1)


def run_one(agent, tid, model, timeout):
    repo = make_repo(agent, tid)
    A.WRITABLE = True
    argv, extra = A.build(agent, model, TASKS[tid]["prompt"])
    env = dict(os.environ); env.update(extra)
    env["PATH"] = PYBIN + os.pathsep + env.get("PATH", "")
    t0 = time.time()
    note, timed_out = "", False
    try:
        r = A.run_cmd(argv, repo, env, timeout)
        tail = ((r.stdout or "") + (r.stderr or "")).strip()
        note = f"exit={r.returncode}"
        if r.returncode != 0:
            note += "; " + tail[-160:].replace("\n", " ")
    except subprocess.TimeoutExpired:
        timed_out = True
        note = f"killed at {timeout}s timeout"
    except Exception as e:  # launcher crash
        note = f"launcher error: {e}"[:200]
    secs = round(time.time() - t0)
    ok, vtail = verify(repo, tid)
    files = changed_files(repo)
    if not ok:
        note += f"; pytest: {vtail[-140:]}"
    note += f"; files changed: {', '.join(files) or 'none'}"
    return {"pass": ok, "seconds": secs, "timeout": timed_out, "note": note, "repo": repo}


def preflight(model):
    """A dead gateway or Ollama must not be recorded as agent failures: do one real chat call first (also warms the model)."""
    import urllib.request
    req = urllib.request.Request(f"{A.BASE}/chat/completions", method="POST", headers={"Authorization": "Bearer " + A.gw_key(), "Content-Type": "application/json"},
                                 data=json.dumps({"model": model, "messages": [{"role": "user", "content": "Reply with the single word OK."}]}).encode())
    with urllib.request.urlopen(req, timeout=600) as r:
        if r.status != 200:
            raise SystemExit(f"gateway preflight failed: HTTP {r.status}")


def cmd_run(a):
    reg = A.registry()
    preflight(a.model)
    ids = a.ids
    if a.all_wired:
        ids = [i for i, d in reg.items() if str(d.get("wired", "")).startswith("verified") and d.get("gateway", True) is not False and i != "continue"]
    res = load()
    for aid in ids:
        if aid not in reg:
            print("unknown agent", aid); continue
        preflight(a.model)
        for tid in a.tasks.split(","):
            key = f"{aid}|{a.model}|{tid}"
            if key in res and not a.force:
                print(f"skip {key} (already recorded)"); continue
            print(f"== {aid} task {tid} ({TASKS[tid]['title']}) model {a.model}", flush=True)
            r = run_one(aid, tid, a.model, a.timeout)
            r.update({"agent": aid, "task": tid, "model": a.model, "date": time.strftime("%Y-%m-%d")})
            res = load(); res[key] = r; save(res)
            print(f"   {'PASS' if r['pass'] else 'FAIL'} {r['seconds']}s  {r['note'][:200]}", flush=True)


def cmd_report(a):
    res = load()
    reg = A.registry()
    rows = {}
    for r in res.values():
        if r["model"] != a.model:
            continue
        rows.setdefault(r["agent"], {})[r["task"]] = r
    date = time.strftime("%Y-%m-%d")
    lines = ["# Agent bench", "",
             f"Model: `{a.model}` through the local gateway (CPU only, Ryzen 7 5700U). Date: {date}. Tasks run sequentially, 10-minute timeout each.", "",
             "Tasks (identical prompt for every agent, throwaway git repo each):", ""]
    for tid, t in TASKS.items():
        lines.append(f"{tid}. {t['title']}: \"{t['prompt']}\"")
    lines += ["", "Success = the bench itself re-runs `python -m pytest -q` in the repo afterwards (task 3 also requires the old name to be gone). "
              "The agent's own claim is ignored. Seconds are wall-clock for the whole agent run including start-up.", "",
              "| agent | task 1 | task 2 | task 3 | score | notes |", "|---|---|---|---|---|---|"]
    scored = {}
    for aid, rr in sorted(rows.items(), key=lambda kv: (-sum(1 for x in kv[1].values() if x["pass"]), kv[0])):
        cells, notes = [], []
        for tid in TASKS:
            x = rr.get(tid)
            if not x:
                cells.append("not run"); continue
            cells.append(("PASS " if x["pass"] else "FAIL ") + f"{x['seconds']}s" + (" (timeout)" if x["timeout"] else ""))
            if not x["pass"]:
                notes.append(f"t{tid}: {x['note'][:110]}")
        done = len(rr)
        sc = sum(1 for x in rr.values() if x["pass"])
        if done == len(TASKS):
            scored[aid] = sc
        lines.append(f"| {aid} | {' | '.join(cells)} | {sc}/{done}{'' if done == len(TASKS) else ' (partial)'} | {'; '.join(notes).replace('|', '/')} |")
    open(os.path.join(ROOT, "docs", "AGENT-BENCH.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    p = os.path.join(ROOT, "config", "agents.json")
    d = json.load(open(p, encoding="utf-8"))
    for ag in d["agents"]:
        if ag["id"] in scored:
            ag["score"] = scored[ag["id"]]; ag["bench_date"] = date; ag["bench_model"] = a.model
    json.dump(d, open(p, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"wrote docs/AGENT-BENCH.md and scores for {len(scored)} agents")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list-tasks")
    r = sub.add_parser("run"); r.add_argument("ids", nargs="*"); r.add_argument("--all-wired", action="store_true")
    r.add_argument("--model", default=DEFAULT_MODEL); r.add_argument("--timeout", type=int, default=600)
    r.add_argument("--tasks", default="1,2,3"); r.add_argument("--force", action="store_true")
    p = sub.add_parser("report"); p.add_argument("--model", default=DEFAULT_MODEL)
    a = ap.parse_args()
    if a.cmd == "list-tasks":
        for tid, t in TASKS.items():
            print(tid, t["title"], "::", t["prompt"])
    elif a.cmd == "run":
        cmd_run(a)
    else:
        cmd_report(a)


if __name__ == "__main__":
    main()
