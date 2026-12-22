"""Agent registry: one place that says, from evidence, how far each coding agent really works.

  python tools/agent_registry.py status [--json]          # every agent, its level and the evidence for it
  python tools/agent_registry.py smoke <id> [--model M]    # one real reply through the gateway; records the result

Levels, each needing the one before it (a level is never granted from a package being present alone):
  available    listed in config/agents.json
  installed    its executable or entry script exists on disk
  configured   tools/agents.py can build a command line and private config for it
  connected    the gateway it talks to answers (needs a running gateway with a key file)
  operational  a recorded smoke run got a real reply through the gateway (ai/agents/smoke.json)
  tested       the agent bench re-ran pytest after the agent worked and it passed at least once (tools/agents_bench*.py)
Evidence files live under AI_HOME and are never committed; the registry only reads them.
"""
import argparse, json, os, re, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import AI_HOME  # noqa: E402

ROOT = os.path.dirname(HERE)
import threading
_BUILD_LOCK = threading.Lock()   # builders use module globals (key, home root); one probe at a time
LEVELS = ["available", "installed", "configured", "connected", "operational", "tested"]
SMOKE = os.path.join(AI_HOME, "agents", "smoke.json")
BENCH = [os.path.join(AI_HOME, "tmp", "bench", "results.json"), os.path.join(AI_HOME, "tmp", "bench", "bench-heavy-results.json")]


def _load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def capabilities():
    return _load(os.path.join(ROOT, "config", "agent-capabilities.json"), {}).get("agents", {})


def gateway_up(timeout=3):
    """True when the gateway answers an authenticated /v1/models call."""
    try:
        key = open(os.path.join(AI_HOME, "run", "gateway-key.txt"), encoding="utf-8").read().strip()
    except OSError:
        return False
    port = os.environ.get("AI_GATEWAY_PORT", "8787")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/models", headers={"Authorization": "Bearer " + key})
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout).read()
        return True
    except Exception:
        return False


def _paths(argv):
    """The on-disk files a command line depends on: the program plus any script path it is given."""
    out = [argv[0]] if argv else []
    out += [a for a in argv[1:4] if isinstance(a, str) and a.lower().endswith((".js", ".mjs", ".cjs", ".py", ".exe"))]
    return out


def _build(aid):
    """-> (argv or None, error). Uses a placeholder key so it works without a running gateway."""
    if aid == "openjarvis":   # the Assistant view runs it as a server, not as a coding-agent CLI
        exe = os.path.join(AI_HOME, "venv-jarvis", "Scripts", "jarvis.exe")
        return [exe, "serve"], ""
    import agents as A, tempfile
    with _BUILD_LOCK:
        return _build_locked(A, aid, tempfile)


def _build_locked(A, aid, tempfile):
    old, old_root = A.gw_key, A.HOME_ROOT
    A.gw_key = lambda: "registry-probe"
    # build into a scratch home: a status check must never overwrite the real config (and key) an agent is using
    A.HOME_ROOT = tempfile.mkdtemp(prefix="registry-probe-")
    try:
        argv, _ = A.build(aid, "auto", "registry probe")
        return argv, ""
    except SystemExit as e:
        return None, str(e)
    except Exception as e:  # a builder that fails is a configuration problem, reported as such
        return None, f"{type(e).__name__}: {e}"
    finally:
        import shutil
        shutil.rmtree(A.HOME_ROOT, ignore_errors=True)
        A.gw_key, A.HOME_ROOT = old, old_root


def bench_evidence():
    """{agent: {"passes": n, "runs": n, "last": date, "models": [...]}} from the bench result files."""
    ev = {}
    for path in BENCH:
        for r in _load(path, {}).values():
            a = ev.setdefault(r["agent"], {"passes": 0, "runs": 0, "last": "", "models": set(), "tasks_passed": set()})
            a["runs"] += 1
            a["last"] = max(a["last"], r.get("date", ""))
            a["models"].add(r.get("model", ""))
            if r.get("pass"):
                a["passes"] += 1
                a["tasks_passed"].add(r.get("task"))
    for a in ev.values():
        a["models"] = sorted(a["models"]); a["tasks_passed"] = sorted(a["tasks_passed"])
    return ev


def status(probe_gateway=True):
    reg = _load(os.path.join(ROOT, "config", "agents.json"), {"agents": []})
    caps, smoke, bench = capabilities(), _load(SMOKE, {}), bench_evidence()
    connected = gateway_up() if probe_gateway else False
    rows = []
    for a in reg.get("agents", []):
        aid = a["id"]
        cap = caps.get(aid, {})
        ev, level, why = {}, "available", []
        argv, err = (None, "launched from an editor, not by this platform") if a.get("kind") == "editor" else _build(aid)
        missing = [p for p in _paths(argv or []) if not os.path.exists(p)] if argv else []
        installed = bool(argv) and not missing
        if installed:
            level = "installed"
        elif argv:
            why.append("missing: " + ", ".join(os.path.basename(p) for p in missing))
        else:
            why.append(err)
        if installed:
            level = "configured"   # the builder wrote its private config and produced a command line
        if level == "configured" and cap.get("uses_gateway", True):
            if connected:
                level = "connected"
            else:
                why.append("gateway not reachable")
        s = smoke.get(aid)
        if level == "connected" and s and s.get("ok"):
            level = "operational"
            ev["smoke"] = {k: s.get(k) for k in ("date", "model", "seconds")}
        elif s:
            ev["smoke"] = {k: s.get(k) for k in ("date", "model", "ok", "seconds")}
        b = bench.get(aid)
        if b:
            ev["bench"] = b
            if level == "operational" and b["passes"] > 0:
                level = "tested"
        rows.append({"id": aid, "name": a.get("name", aid), "version": a.get("version", ""), "kind": a.get("kind", ""),
                     "level": level, "rank": LEVELS.index(level), "why_not_higher": [w for w in why if w],
                     "evidence": ev, "capabilities": cap, "integration": _integration(level, b, cap)})
    for s in reg.get("skipped", []):
        rows.append({"id": s["name"].lower().replace(" ", "-"), "name": s["name"], "version": "", "kind": "skipped", "level": "unsupported",
                     "rank": -1, "why_not_higher": [s["why"]], "evidence": {}, "capabilities": {}, "integration": "unsupported"})
    return {"checked": time.strftime("%Y-%m-%d %H:%M:%S"), "gateway": connected, "levels": LEVELS, "agents": rows}


def _integration(level, bench, cap):
    """Classification from evidence: 'fully integrated' needs a passing coding task, not just a launch."""
    if cap.get("requires"):
        return "requires " + cap["requires"]
    if cap.get("not_wired"):
        return "deliberately not wired"
    if "editor" in (cap.get("role") or []):
        return "editor extension (not launched here)"
    if "assistant" in (cap.get("role") or []):
        return "assistant (see the Assistant view)"
    if level == "tested":
        return "fully integrated"
    if level in ("operational", "connected", "configured", "installed"):
        return "partially integrated"
    return "not installed"


SMOKE_PROMPT = "Reply with the single word OK."


def replied_ok(out, prompt=SMOKE_PROMPT):
    """True when the agent's output holds a standalone OK that is not the echoed prompt or an HTTP status line.
    Agents like gptme print the reply early and then more session text, so the whole output is searched."""
    text = (out or "").replace(prompt, " ")
    text = re.sub(r"\b\d{3} OK\b", " ", text)            # "HTTP/1.1 200 OK" in debug logs is not a reply
    return bool(re.search(r"(?<![A-Za-z])OK(?![A-Za-z])", text))


def smoke(aid, model="auto", timeout=600):
    """One real reply through the gateway, recorded with its date and model. Not a coding test: see the bench for that."""
    import agents as A
    argv, env_extra = A.build(aid, model, SMOKE_PROMPT)
    env = dict(os.environ); env.update(env_extra)
    work = os.path.join(AI_HOME, "agents", f"work-{aid}")
    os.makedirs(work, exist_ok=True)
    t0 = time.time()
    try:
        r = A.run_cmd(argv, work, env, timeout)
        out = ((r.stdout or "") + (r.stderr or ""))
        ok = r.returncode == 0 and replied_ok(out, SMOKE_PROMPT)
        note = out.strip()[-300:]
    except Exception as e:
        ok, note = False, f"{type(e).__name__}: {e}"[:300]
    rec = _load(SMOKE, {})
    rec[aid] = {"ok": ok, "model": model, "date": time.strftime("%Y-%m-%d"), "seconds": round(time.time() - t0, 1), "note": note}
    os.makedirs(os.path.dirname(SMOKE), exist_ok=True)
    json.dump(rec, open(SMOKE, "w", encoding="utf-8"), indent=1)
    return rec[aid]


def main():
    for st in (sys.stdout, sys.stderr):
        try: st.reconfigure(errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s1 = sub.add_parser("status"); s1.add_argument("--json", action="store_true")
    s2 = sub.add_parser("smoke"); s2.add_argument("id"); s2.add_argument("--model", default="auto"); s2.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    if a.cmd == "smoke":
        print(json.dumps(smoke(a.id, a.model, a.timeout), indent=1))
        return
    st = status()
    if a.json:
        print(json.dumps(st, indent=1, default=list))
        return
    print(f"gateway: {'up' if st['gateway'] else 'down'}   ({st['checked']})")
    for r in sorted(st["agents"], key=lambda r: -r["rank"]):
        b = r["evidence"].get("bench")
        extra = f"bench {b['passes']}/{b['runs']}" if b else ""
        print(f"{r['level']:12} {r['id']:18} {r['integration']:22} {extra:12} {'; '.join(r['why_not_higher'])[:70]}")


if __name__ == "__main__":
    main()
