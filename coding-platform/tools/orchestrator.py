"""Multi-agent orchestrator: split a task into role-based subtasks, run independent ones in parallel in isolated git
worktrees, merge them in order on an integration branch, run the tests, and record everything in the task store.

  python tools/orchestrator.py run "<task>" --repo PATH --plan plan.json [--test CMD] [--parallel 2] [--model auto]
  python tools/orchestrator.py plan "<task>" --repo PATH [--model auto]      # ask a model for a plan; prints it (no work)

A plan is JSON: {"subtasks": [{"id": "api", "role": "backend", "prompt": "...", "files": ["app/api.py"],
                               "depends_on": [], "agent": "aider"}]}
Rules the orchestrator enforces:
  - file ownership: two subtasks that own the same file never run at the same time (the later one waits);
  - every subtask works in its own worktree on its own branch, cut from the integration branch at that moment;
  - a subtask that changed files it does not own is flagged in its result message (not silently merged);
  - merges happen one at a time with `git merge --no-ff`; a conflict aborts that merge and fails the subtask;
  - the test command runs on the integration branch after all merges; the task never pushes or merges into your
    own branch: you get the integration branch to review;
  - attempts, budget and the state history are kept by tools/taskstore.py, so nothing loops forever.
Subtasks report through structured result messages (dicts), stored as task events, not free text.
"""
import argparse, json, os, re, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import AI_HOME  # noqa: E402
import taskstore  # noqa: E402

ROLES = {   # role -> preferred agents, best first (only installed and runnable ones are used)
    "architect": ["opencode", "aider"], "backend": ["aider", "opencode", "qwen"], "frontend": ["aider", "opencode", "qwen"],
    "database": ["aider", "opencode"], "testing": ["aider", "opencode"], "security": ["aider", "opencode"],
    "debugger": ["aider", "opencode"], "docs": ["aider", "opencode"], "review": ["aider"],
}
GIT_ID = ["-c", "user.name=Adapt AI", "-c", "user.email=adapt-ai@localhost", "-c", "core.autocrlf=false"]


def git(*args, cwd, check=True):
    r = subprocess.run(["git", *GIT_ID, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


# ---------------------------------------------------------------- plan
def validate_plan(plan):
    subs = plan.get("subtasks") if isinstance(plan, dict) else None
    if not isinstance(subs, list) or not subs:
        raise ValueError("plan needs a non-empty 'subtasks' list")
    ids = set()
    for s in subs:
        if not isinstance(s, dict) or not s.get("id") or not str(s.get("prompt") or "").strip():
            raise ValueError("every subtask needs an id and a prompt")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", s["id"]) or s["id"] in ids:
            raise ValueError(f"bad or duplicate subtask id: {s['id']!r}")
        ids.add(s["id"])
        s.setdefault("role", "backend"); s.setdefault("files", []); s.setdefault("depends_on", [])
        for f in s["files"]:
            if os.path.isabs(f) or ".." in f.replace("\\", "/").split("/"):
                raise ValueError(f"subtask {s['id']}: owned file must be inside the repo: {f}")
    for s in subs:
        for d in s["depends_on"]:
            if d not in ids:
                raise ValueError(f"subtask {s['id']} depends on unknown {d}")
    layers(subs)   # raises on cycles
    return subs


def layers(subs):
    """Order subtasks into waves: dependencies first, and no two subtasks owning the same file in one wave."""
    done, left, out = set(), {s["id"]: s for s in subs}, []
    while left:
        ready = [s for s in left.values() if set(s["depends_on"]) <= done]
        if not ready:
            raise ValueError("plan has a dependency cycle: " + ", ".join(sorted(left)))
        wave, owned = [], set()
        for s in ready:
            files = {f.replace("\\", "/").lower() for f in s["files"]}
            if files & owned:
                continue                       # same file as another subtask in this wave: waits for the next wave
            wave.append(s); owned |= files
        out.append(wave)
        for s in wave:
            done.add(s["id"]); left.pop(s["id"])
    return out


def ask_plan(task, repo, model="auto", timeout=900):
    """Ask a model (through the gateway) for a plan in the JSON shape above; validated before use."""
    import ctx
    try:
        context = ctx.context(repo, task, budget=1500) if hasattr(ctx, "context") else ""
    except Exception:
        context = ""
    prompt = ("Split this software task into 1-5 subtasks for separate coding agents. Answer with JSON only, shaped "
              '{"subtasks":[{"id":"short-id","role":"backend|frontend|database|testing|security|docs","prompt":"...",'
              '"files":["relative/path"],"depends_on":["other-id"]}]}. Give each subtask the files it may change.\n\n'
              f"Task: {task}\n\nRepository context:\n{context}")
    key = open(os.path.join(AI_HOME, "run", "gateway-key.txt"), encoding="utf-8").read().strip()
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{os.environ.get('AI_GATEWAY_PORT', '8787')}/v1/chat/completions",
                                 data=json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    body = json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout))
    text = body["choices"][0]["message"]["content"] or ""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("the model returned no JSON plan")
    plan = json.loads(m.group(0))
    validate_plan(plan)
    return plan


# ---------------------------------------------------------------- run
def default_runner(sub, wt, model, timeout):
    """Run the subtask's agent in its worktree with tools/agents.py. -> (exit code or None on timeout, output tail)."""
    import agents as A, auto, agent as AG
    aid = sub.get("agent") or _pick_agent(sub.get("role"))
    owned = ", ".join(sub["files"]) or "the files you need"
    prompt = f"{sub['prompt']}\n\nOnly change: {owned}. Do not edit tests unless this subtask is about tests."
    A.WRITABLE = True
    argv, extra = A.build(aid, model, prompt)
    # same scrubbed environment as auto mode: sandbox HOME, no unrelated secrets, outbound network blocked
    # (agents only talk to the local gateway, which is exempt)
    env = AG.scrubbed_env(local_only=True, repo=wt)
    env.update(extra)
    return auto.run_cmd(argv, wt, env, timeout, clean_env=True)


def _pick_agent(role):
    try:
        import agent_registry
        levels = {r["id"]: r["rank"] for r in agent_registry.status(probe_gateway=False)["agents"]}
    except Exception:
        levels = {}
    for aid in ROLES.get(role or "backend", ROLES["backend"]):
        if levels.get(aid, 0) >= 2:      # at least configured on this machine
            return aid
    return "aider"


def run(task, repo, plan, test="", parallel=2, model="auto", timeout=900, runner=None, test_runner=None, store=None,
        max_attempts=1, budget_seconds=None):
    """-> result dict. The integration branch holds every merged subtask; your branch is never touched."""
    runner = runner or default_runner
    st = store or taskstore.Store()
    subs = validate_plan(plan)
    tid = st.create("orchestrated", task, repo=repo, test=test or None, agent="orchestrator",
                    max_attempts=max_attempts, budget_seconds=budget_seconds)
    st.transition(tid, "PLANNING", "plan accepted", data={"subtasks": [{k: s[k] for k in ("id", "role", "files", "depends_on")} for s in subs]})
    base = git("rev-parse", "HEAD", cwd=repo)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    integ = f"adapt/{stamp}-integration"
    git("branch", integ, base, cwd=repo)
    wt_root = os.path.join(AI_HOME, "workspaces", f"orch-{stamp}")
    os.makedirs(wt_root, exist_ok=True)
    integ_wt = os.path.join(wt_root, "integration")
    git("worktree", "add", integ_wt, integ, cwd=repo)
    st.checkpoint(tid, "base", commit_sha=base, data={"integration_branch": integ})
    st.transition(tid, "ASSIGNED", "subtasks assigned", data={s["id"]: s.get("agent") or _pick_agent(s["role"]) for s in subs})
    st.transition(tid, "EXECUTING", "running subtasks")
    lock = threading.Lock()
    results = {}

    def one(sub):
        failed_deps = [d for d in sub["depends_on"] if results.get(d, {}).get("status") != "done"]
        if failed_deps:   # never build on work that did not land: report it instead of running the agent
            msg = {"subtask": sub["id"], "role": sub["role"], "agent": sub.get("agent") or "", "exit": None, "branch": "",
                   "changed_files": [], "outside_ownership": [], "seconds": 0, "status": "skipped",
                   "reason": "dependency not done: " + ", ".join(failed_deps)}
            with lock:
                results[sub["id"]] = msg
                st.checkpoint(tid, f"subtask {sub['id']}: skipped", data=msg)
            return msg
        head = git("rev-parse", "HEAD", cwd=integ_wt)
        br = f"adapt/{stamp}-{sub['id']}"
        wt = os.path.join(wt_root, sub["id"])
        git("worktree", "add", "-b", br, wt, head, cwd=repo)
        t0 = time.time()
        try:
            rc, out = runner(sub, wt, model, timeout)
        except Exception as e:
            rc, out = 1, f"{type(e).__name__}: {e}"
        git("add", "-A", cwd=wt)
        if git("status", "--porcelain", cwd=wt):
            git("commit", "-q", "-m", f"adapt: {sub['role']} subtask {sub['id']}", cwd=wt)
        changed = [l for l in git("diff", "--name-only", head, "HEAD", cwd=wt).splitlines() if l]
        owned = {f.replace("\\", "/").lower() for f in sub["files"]}
        outside = [f for f in changed if owned and f.lower() not in owned]
        msg = {"subtask": sub["id"], "role": sub["role"], "agent": sub.get("agent") or _pick_agent(sub["role"]),
               "exit": rc, "branch": br, "changed_files": changed, "outside_ownership": outside,
               "seconds": round(time.time() - t0, 1), "status": "timeout" if rc is None else ("no-change" if not changed else "done"),
               "tail": (out or "")[-400:]}
        with lock:
            if msg["status"] == "done":
                r = subprocess.run(["git", *GIT_ID, "merge", "--no-ff", "-m", f"adapt: merge {sub['id']}", br], cwd=integ_wt,
                                   capture_output=True, text=True)
                if r.returncode:
                    subprocess.run(["git", "merge", "--abort"], cwd=integ_wt, capture_output=True)
                    msg["status"] = "conflict"
                    msg["conflict"] = (r.stdout + r.stderr)[-300:]
                else:
                    msg["merged"] = git("rev-parse", "HEAD", cwd=integ_wt)
            results[sub["id"]] = msg
            st.checkpoint(tid, f"subtask {sub['id']}: {msg['status']}", commit_sha=msg.get("merged"), data=msg)
        return msg

    for wave in layers(subs):
        with ThreadPoolExecutor(max_workers=max(1, int(parallel))) as ex:
            list(ex.map(one, wave))
    bad = [m for m in results.values() if m["status"] != "done"]
    tests = None
    if test:
        st.transition(tid, "TESTING", "running tests on the integration branch")
        if test_runner:
            trc, tout = test_runner(test, integ_wt)
        else:
            # the owner's own test command, typed by them (same as auto.py), run inside the throwaway integration worktree
            r = subprocess.run(test, shell=True, cwd=integ_wt, capture_output=True, text=True, timeout=900)
            trc, tout = r.returncode, (r.stdout + r.stderr)
        tests = {"passed": trc == 0, "tail": tout[-600:]}
    ok = not bad and (tests is None or tests["passed"])
    summary = {"ok": ok, "integration_branch": integ, "worktree": integ_wt, "base": base, "subtasks": list(results.values()),
               "tests": tests, "review": f'git -C "{repo}" diff {base}...{integ}', "merge": f'git -C "{repo}" merge {integ}'}
    why = "" if ok else ("subtasks not done: " + ", ".join(f"{m['subtask']} ({m['status']})" for m in bad) if bad else "tests failed")
    st.transition(tid, "COMPLETED" if ok else "FAILED", why or "all subtasks merged and tests passed", result=summary,
                  branch=integ, error=why or None)
    summary["task_id"] = tid
    return summary


def main():
    for s_ in (sys.stdout, sys.stderr):
        try: s_.reconfigure(errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("task"); r.add_argument("--repo", required=True); r.add_argument("--plan", required=True)
    r.add_argument("--test", default=""); r.add_argument("--parallel", type=int, default=2); r.add_argument("--model", default="auto")
    r.add_argument("--timeout", type=int, default=900)
    p = sub.add_parser("plan"); p.add_argument("task"); p.add_argument("--repo", required=True); p.add_argument("--model", default="auto")
    a = ap.parse_args()
    if a.cmd == "plan":
        print(json.dumps(ask_plan(a.task, a.repo, a.model), indent=1))
        return
    plan = json.load(open(a.plan, encoding="utf-8"))
    res = run(a.task, os.path.realpath(a.repo), plan, a.test, a.parallel, a.model, a.timeout)
    print("RESULT:" + json.dumps(res))


if __name__ == "__main__":
    main()
