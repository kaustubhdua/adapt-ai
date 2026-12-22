"""GitHub integration: branches and pushes through the git CLI (your normal git credentials), pull requests, issues
and CI status through the GitHub REST API with a token you provide in GITHUB_TOKEN (never stored by this platform).

  python tools/github_int.py status <repo>                         # remote, branch, ahead/behind, token present?
  python tools/github_int.py push <repo> <branch>                  # refuses protected branches unless --allow-protected
  python tools/github_int.py pr <repo> <branch> --title T [--body B] [--base master] [--draft]
  python tools/github_int.py checks <repo> <ref>                   # CI runs for a commit or branch
  python tools/github_int.py issues <repo> [--state open]

Safety: never force-pushes; refuses to push to the default branch or any branch listed in KD_PROTECTED_BRANCHES
(default: main, master, the remote's default) unless --allow-protected is given; never merges pull requests.
"""
import argparse, json, os, re, subprocess, sys, urllib.error, urllib.request

API = os.environ.get("KD_GITHUB_API", "https://api.github.com")


def git(*args, cwd):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def owner_repo(repo, remote="origin"):
    url = git("remote", "get-url", remote, cwd=repo)
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if not m:
        raise ValueError(f"remote '{remote}' is not a GitHub repository: {url}")
    return m.group(1), m.group(2)


def _token():
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not t:
        raise PermissionError("set GITHUB_TOKEN (a fine-grained token with Pull requests: read/write, Issues: read, "
                              "Actions: read on this repository) to use the GitHub API")
    return t


def api(method, path, body=None, token=None):
    """GitHub REST call. Writes need a token; reads go without one when none is set (public repositories only,
    60 requests an hour), so CI status works out of the box for public repos."""
    tok = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or (None if method == "GET" else _token())
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                                          "User-Agent": "adapt-ai-coding-platform",
                                          **({"Authorization": "Bearer " + tok} if tok else {}),
                                          **({"Content-Type": "application/json"} if body is not None else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"GitHub API {method} {path}: HTTP {e.code} {msg}") from None


def protected(repo, branch, remote="origin"):
    names = {b.strip() for b in os.environ.get("KD_PROTECTED_BRANCHES", "main,master").split(",") if b.strip()}
    try:
        head = git("symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD", cwd=repo)
        names.add(head.split("/", 1)[1])
    except RuntimeError:
        pass
    return branch in names


def push(repo, branch, remote="origin", allow_protected=False):
    if protected(repo, branch, remote) and not allow_protected:
        raise PermissionError(f"'{branch}' is protected: pushing to it needs explicit permission (--allow-protected)")
    git("push", remote, f"{branch}:{branch}", cwd=repo)          # never --force
    return {"pushed": branch, "remote": remote}


def status(repo, remote="origin"):
    o, r = owner_repo(repo, remote)
    branch = git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo)
    out = {"repository": f"{o}/{r}", "branch": branch, "token": bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))}
    try:
        ahead, behind = git("rev-list", "--left-right", "--count", f"HEAD...{remote}/{branch}", cwd=repo).split()
        out.update(ahead=int(ahead), behind=int(behind))
    except RuntimeError:
        out["upstream"] = "none"
    return out


def create_pr(repo, branch, title, body="", base=None, draft=False, remote="origin", token=None):
    o, r = owner_repo(repo, remote)
    if not base:
        base = api("GET", f"/repos/{o}/{r}", token=token).get("default_branch", "main")
    if branch == base:
        raise ValueError("head and base are the same branch")
    pr = api("POST", f"/repos/{o}/{r}/pulls", {"title": title, "head": branch, "base": base, "body": body, "draft": draft}, token)
    return {"number": pr.get("number"), "url": pr.get("html_url"), "state": pr.get("state"), "draft": pr.get("draft")}


def checks(repo, ref, remote="origin", token=None):
    o, r = owner_repo(repo, remote)
    runs = api("GET", f"/repos/{o}/{r}/actions/runs?head_sha={ref}" if re.fullmatch(r"[0-9a-f]{7,40}", ref)
               else f"/repos/{o}/{r}/actions/runs?branch={ref}&per_page=10", token=token)
    return [{"name": x.get("name"), "sha": (x.get("head_sha") or "")[:7], "status": x.get("status"), "conclusion": x.get("conclusion"),
             "url": x.get("html_url")} for x in runs.get("workflow_runs", [])]


def issues(repo, state="open", remote="origin", token=None):
    o, r = owner_repo(repo, remote)
    rows = api("GET", f"/repos/{o}/{r}/issues?state={state}&per_page=30", token=token)
    return [{"number": i["number"], "title": i["title"], "state": i["state"], "url": i["html_url"]}
            for i in rows if "pull_request" not in i]


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status"); s.add_argument("repo")
    p = sub.add_parser("push"); p.add_argument("repo"); p.add_argument("branch"); p.add_argument("--allow-protected", action="store_true")
    pr = sub.add_parser("pr"); pr.add_argument("repo"); pr.add_argument("branch"); pr.add_argument("--title", required=True)
    pr.add_argument("--body", default=""); pr.add_argument("--base"); pr.add_argument("--draft", action="store_true")
    c = sub.add_parser("checks"); c.add_argument("repo"); c.add_argument("ref")
    i = sub.add_parser("issues"); i.add_argument("repo"); i.add_argument("--state", default="open")
    a = ap.parse_args()
    if a.cmd == "status":
        out = status(a.repo)
    elif a.cmd == "push":
        out = push(a.repo, a.branch, allow_protected=a.allow_protected)
    elif a.cmd == "pr":
        out = create_pr(a.repo, a.branch, a.title, a.body, a.base, a.draft)
    elif a.cmd == "checks":
        out = checks(a.repo, a.ref)
    else:
        out = issues(a.repo, a.state)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
