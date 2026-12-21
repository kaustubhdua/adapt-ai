"""Work through a queue of coding tasks, within limits YOU set, surviving provider rate limits.

  work.py --queue tasks.txt [--max-tasks 10] [--max-minutes 120] [--max-attempts 3] [--gateway] [--dry-run]

Queue file: one task per line, fields separated by " | ":   <repo path> | <what to do> [| <test command>]
Blank lines and lines starting with # are ignored. Example:
  D:\\code\\shop | Add input validation to checkout() | python -m pytest -q

For each task it runs tools/agent.py (throwaway worktree + branch, your repo is never edited directly). If a task fails
while the gateway reports every cloud provider is rate-limited, it sleeps until the earliest one comes back and retries
(up to --max-attempts), as long as that fits inside --max-minutes. It stops when the task count, the time limit or the
gateway's daily budget (AI_BUDGET_REQUESTS / AI_BUDGET_TOKENS) is reached, and writes a summary you can read afterwards.
"""
import argparse, json, os, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import AI_HOME, ROOT  # noqa: E402

PY = os.path.join(AI_HOME, "venv", "Scripts", "python.exe")


def gateway_status():
    port = os.environ.get("AI_GATEWAY_PORT", "8787")
    try:
        key = open(os.path.join(AI_HOME, "run", "gateway-key.txt")).read().strip()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/status", headers={"Authorization": "Bearer " + key})
        return json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5))
    except Exception:
        return None


def parse_queue(path):
    tasks = []
    for n, line in enumerate(open(path, encoding="utf-8"), 1):
        line = line.strip().rstrip("|").strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(" | ")]
        if len(parts) < 2:
            print(f"line {n}: expected '<repo> | <task> [| <test cmd>]', skipping")
            continue
        tasks.append({"repo": parts[0], "prompt": parts[1], "test": parts[2] if len(parts) > 2 else ""})
    return tasks


def run_task(t, gateway, skill="", agent=""):
    """skill: ''/'auto' = pick from the prompt, 'none' = no skill, else an id. agent: ''/'aider' = Aider only (tools/agent.py),
    'auto' = tools/auto.py failover over the ranked agents, any other id = that agent via auto.py."""
    import auto
    if agent in ("auto",) or (agent and agent != "aider"):
        cmd = [PY, "-u", os.path.join(HERE, "auto.py"), "do", t["prompt"], "--repo", t["repo"]]
        if t["test"]:
            cmd += ["--test", t["test"]]
        if agent != "auto":
            cmd += ["--agents", agent, "--max-agents", "1"]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = p.stdout + p.stderr
        res = None
        for line in out.splitlines()[::-1]:
            if line.startswith("RESULT:"):
                res = json.loads(line[7:])
                break
        if res:
            win = next((x for x in res.get("attempts", []) if x.get("ok")), None)
            res["branch"] = (win or {}).get("branch", "")
        return p.returncode, res, out
    cmd = [PY, "-u", os.path.join(HERE, "agent.py"), "--repo", t["repo"], "--prompt", t["prompt"]]
    if t["test"]:
        cmd += ["--test", t["test"]]
    if skill in ("", "auto"):
        try:
            sk = auto.plan(t["prompt"], t["repo"])["skill"]
        except Exception:
            sk = ""
    else:
        sk = "" if skill == "none" else skill
    if sk:
        cmd += ["--skill", sk, "--skill-budget", "2000"]
    if gateway:
        cmd.append("--gateway")
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = p.stdout + p.stderr
    res = None
    for line in out.splitlines()[::-1]:
        if line.startswith("RESULT:"):
            res = json.loads(line[7:])
            break
    return p.returncode, res, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--queue", required=True)
    ap.add_argument("--max-tasks", type=int, default=10)
    ap.add_argument("--max-minutes", type=float, default=120)
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--gateway", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skill", default="", help="'' or auto = pick per task, none = no skill, or a skill id")
    ap.add_argument("--agent", default="", help="'' or aider = Aider only, auto = failover over ranked agents, or an agent id")
    a = ap.parse_args()
    tasks = parse_queue(a.queue)[: a.max_tasks]
    t_end = time.time() + a.max_minutes * 60
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log = os.path.join(AI_HOME, "logs", f"work-{stamp}.json")
    done = []
    print(f"{len(tasks)} task(s), limit {a.max_minutes:g} min, up to {a.max_attempts} attempt(s) each")
    for i, t in enumerate(tasks, 1):
        if a.dry_run:
            print(f"[{i}] would run: {t}")
            continue
        for attempt in range(1, a.max_attempts + 1):
            if time.time() >= t_end:
                print("time limit reached - stopping")
                break
            print(f"[{i}/{len(tasks)}] attempt {attempt}: {t['prompt'][:70]}", flush=True)
            rc, res, out = run_task(t, a.gateway, a.skill, a.agent)
            ok = bool(res and res.get("ok"))
            rec = {"task": t, "attempt": attempt, "ok": ok, "result": res, "tail": out[-600:]}
            if ok:
                print(f"    done -> branch {res.get('branch')}", flush=True)
                break
            st = gateway_status() if a.gateway else None
            if st and st.get("budget_left_msg"):
                rec["stopped"] = st["budget_left_msg"]
                print("    " + st["budget_left_msg"] + " - stopping")
                done.append(rec)
                json.dump(done, open(log, "w", encoding="utf-8"), indent=1)
                print(f"summary: {log}")
                return
            waits = [r["retry_in_s"] for r in (st or {}).get("providers", []) if r["state"] == "cooling"]
            ready = [r for r in (st or {}).get("providers", []) if r["state"] == "ready"]
            if waits and not ready and attempt < a.max_attempts:
                w = min(waits) + 2
                if time.time() + w < t_end:
                    print(f"    every provider is rate-limited; sleeping {w}s then retrying", flush=True)
                    time.sleep(w)
                    continue
            print("    failed" + (": " + out[-200:].strip().replace("\n", " ") if out else ""), flush=True)
            break
        done.append(rec)
        json.dump(done, open(log, "w", encoding="utf-8"), indent=1)
    okn = sum(1 for d in done if d["ok"])
    print(f"finished: {okn}/{len(done)} tasks succeeded. Review each branch with git before merging. summary: {log}")


if __name__ == "__main__":
    main()
