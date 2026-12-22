"""Shared helpers (stdlib only so every script runs with the plain venv python)."""
import json
import os
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AI_HOME = os.environ.get("AI_HOME", r"D:\kd ai\ai")


def load_config():
    with open(os.path.join(ROOT, "config", "models.json"), encoding="utf-8") as f:
        return json.load(f)


def ollama_url(cfg=None):
    cfg = cfg or load_config()
    host = os.environ.get("OLLAMA_HOST")
    if host:
        return host if host.startswith("http") else "http://" + host
    return cfg["ollama_url"]


def http_json(url, payload=None, timeout=600, method=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data, method=method or ("POST" if data is not None else "GET"),
        headers={"Content-Type": "application/json"})
    # Bypass any proxy env: local calls must stay local.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def installed_models(cfg=None):
    try:
        tags = http_json(ollama_url(cfg) + "/api/tags", timeout=5)
    except Exception:
        return {}
    return {m["name"]: m for m in tags.get("models", [])}


def has_model(name, installed):
    return name in installed or (":" not in name and name + ":latest" in installed)


def resolve_test_cmd(test, repo):
    """Make a test command usable inside a throwaway worktree of `repo`.

    Worktrees hold only tracked files, so a command that starts with an untracked local path (".venv\\Scripts\\python",
    "venv/bin/pytest", "node_modules/.bin/jest") would not exist there. Such a leading path is pointed at the original
    repository's copy; the command still runs inside the worktree, so it tests the worktree's code. Tracked paths
    (a scripts/test.sh in git) are left alone so the worktree's own version runs.
    """
    import shlex, subprocess
    if not test or not repo:
        return test
    s = test.strip()
    if s.startswith('"'):
        end = s.find('"', 1)
        first, rest = (s[1:end], s[end + 1:]) if end > 0 else (s, "")
    else:
        parts = s.split(None, 1)
        first, rest = parts[0], (" " + parts[1] if len(parts) > 1 else "")
    if os.path.isabs(first) or not any(sep in first for sep in ("/", "\\")):
        return test                                   # an absolute path, or a program on PATH ("pytest", "npm test")
    full = os.path.join(repo, first)
    cand = [full] + ([full + ext for ext in (".exe", ".cmd", ".bat")] if os.name == "nt" else [])
    hit = next((c for c in cand if os.path.isfile(c)), None)
    if not hit:
        return test
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", os.path.relpath(hit, repo)], cwd=repo,
                             capture_output=True, text=True).returncode == 0
    if tracked:
        return test
    quoted = f'"{os.path.realpath(full)}"' if os.name == "nt" else shlex.quote(os.path.realpath(full))
    return quoted + rest
