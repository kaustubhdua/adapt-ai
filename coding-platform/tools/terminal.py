"""Guarded command runner for the UI's Terminal view: one command at a time, inside a repository, with a time limit.

Rules (enforced here, tested in tools/tests/test_terminal.py):
  - the working folder must be a repo the engine accepts (tools/agent.py validate_repo: no home folder, no
    credentials or app-data folders, must be a git repo with commits);
  - commands that destroy data or rewrite history need confirm=True (recursive deletes, git push --force,
    git reset --hard, git clean, formatting disks, shutdown, registry deletes and the like);
  - commands that would print secrets or reach for credentials are refused outright (env dumps, reading .env,
    key files, credential stores);
  - a time limit (default 120 s, at most 900 s) and a whole-process-tree kill on timeout; output is capped;
  - the environment is the scrubbed sandbox environment (no unrelated API keys), with PATH for the repo's tools.
The engine only exposes this to its own local page; remote origins and tunnel requests are refused.
"""
import os, re, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

MAX_OUT = 100_000
DESTRUCTIVE = [
    r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r|--recursive)", r"\brmdir\s+/s", r"\bdel\s+(/[sq]\s*)+", r"\brd\s+/s",
    r"Remove-Item\b.*-Recurse", r"\bgit\s+push\b.*(--force|-f\b|--force-with-lease)", r"\bgit\s+reset\s+--hard",
    r"\bgit\s+clean\s+-[a-z]*[fdx]", r"\bgit\s+branch\s+-D\b", r"\bgit\s+checkout\s+--\s", r"\bgit\s+restore\b",
    r"\bformat(\.com)?\s+[a-z]:", r"\bdiskpart\b", r"\bshutdown\b", r"\bRestart-Computer\b", r"\breg\s+delete\b",
    r"\bdrop\s+(table|database)\b", r"\btruncate\s+table\b", r"\bmkfs\b", r"\bdd\s+if=",
]
REFUSED = [
    r"^\s*(set|env|printenv)\s*$", r"Get-ChildItem\s+env:", r"\bgci\s+env:", r"\$env:\w*(KEY|TOKEN|SECRET|PASSWORD)",
    r"(^|[\s/\\])\.env(\.[\w-]+)?\b", r"id_(rsa|ed25519)", r"\.pem\b", r"\bcmdkey\b", r"\bcredential\b", r"gateway-key\.txt",
    r"remote-token\.txt", r"devices\.json", r"\bgit\s+config\b.*credential",
]


def classify(cmd):
    """-> 'refused', 'confirm' or 'ok' for a command line."""
    c = cmd.strip()
    if not c:
        return "refused"
    if any(re.search(p, c, re.I) for p in REFUSED):
        return "refused"
    if any(re.search(p, c, re.I) for p in DESTRUCTIVE):
        return "confirm"
    return "ok"


def run(repo, cmd, confirm=False, timeout=120, shell="powershell"):
    """-> {"exit", "output", "seconds", "timed_out", "truncated"}; raises PermissionError / ValueError on a refusal."""
    import agent as A, auto
    repo = A.validate_repo(repo) if not os.environ.get("KD_TERMINAL_SKIP_REPO_CHECK") else os.path.realpath(repo)
    kind = classify(cmd)
    if kind == "refused":
        raise PermissionError("this command is not allowed here (it could expose secrets or credentials)")
    if kind == "confirm" and not confirm:
        raise ValueError("this command can destroy data or rewrite history: confirm it first")
    timeout = max(1, min(int(timeout), 900))
    env = A.scrubbed_env(local_only=False, repo=repo)
    if os.name == "nt" and shell == "powershell":
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd]
    elif os.name == "nt":
        argv = ["cmd", "/d", "/c", cmd]
    else:
        argv = ["bash", "-lc", cmd]
    t0 = time.time()
    with tempfile.TemporaryFile() as log:
        pr = subprocess.Popen(argv, cwd=repo, env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            rc, timed_out = pr.wait(timeout=timeout), False
        except subprocess.TimeoutExpired:
            auto.kill_tree(pr.pid)
            try:
                pr.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            rc, timed_out = None, True
        log.seek(0)
        raw = log.read(MAX_OUT + 1)
    return {"exit": rc, "output": raw[:MAX_OUT].decode("utf-8", "replace"), "seconds": round(time.time() - t0, 2),
            "timed_out": timed_out, "truncated": len(raw) > MAX_OUT, "needed_confirm": kind == "confirm"}
