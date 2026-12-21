"""Turn YOUR OWN git repos into fine-tuning examples (JSONL, chat format). Runs locally, stdlib only.

  mkdata.py mine --repo D:\\code\\proj1 --repo D:\\code\\proj2 --out train\\data\\mine.jsonl
                 [--verify "python -m pytest -q"] [--max-files 2] [--max-chars 12000] [--limit 2000]

One example per commit: the model sees the commit message + the touched files BEFORE the change and must
output the touched files AFTER the change (whole files, same format as eval/run_eval.py).

Rules baked in (read them, they matter):
  * Only mine repos you own or have the right to train on. Check licences of any third-party code.
  * Commits whose diff looks like it contains a secret are dropped. Binary/huge/generated files are skipped.
  * --verify runs YOUR command at each commit in a throwaway worktree (this executes your repo's code, so only
    use it on repos you trust). Commits where it fails are dropped: that is how bad/broken history is filtered.
  * Never mix the benchmark tasks (eval/tasks.py) into training data: it would make the benchmark meaningless.
"""
import argparse, hashlib, json, os, re, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
from common import AI_HOME  # noqa: E402

LANG = {".py": "python", ".js": "javascript", ".ts": "typescript", ".jsx": "jsx", ".tsx": "tsx", ".go": "go",
        ".rs": "rust", ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".cs": "csharp", ".rb": "ruby",
        ".php": "php", ".sh": "bash", ".ps1": "powershell", ".sql": "sql", ".kt": "kotlin", ".swift": "swift"}
SKIP_PATH = re.compile(r"(^|/)(node_modules|dist|build|vendor|migrations|\.venv|venv)/|\.min\.|-lock\.|\.lock$|package-lock|_pb2")
SECRET = re.compile(r"(sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|"
                    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]))")
LOW_VALUE = re.compile(r"^(wip|update|fix|fixes|misc|stuff|test|tests|merge|initial commit|commit|changes|\.+)\b", re.I)
SYSTEM = ("You are an expert programmer. Follow the task exactly and reply with the COMPLETE new contents of each "
          "changed file, each under a '### <path>' heading in its own fenced code block.")


def git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode:
        raise RuntimeError(p.stderr.strip()[:200])
    return p.stdout


def show(repo, rev, path):
    p = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True)
    if p.returncode:
        return None
    try:
        return p.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def fence(lang, text):
    return f"```{lang}\n{text.rstrip()}\n```"


def verify(repo, sha, cmd):
    """Run cmd at commit sha in a throwaway worktree; True if exit code 0."""
    wt = tempfile.mkdtemp(prefix="mk-", dir=os.path.join(AI_HOME, "tmp"))
    os.rmdir(wt)
    try:
        git(repo, "worktree", "add", "--detach", wt, sha)
        env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD", k, re.I)}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # shell=True is deliberate: `cmd` is the command YOU typed on this script's command line (like a test command),
        # never text taken from repo content, commit messages or model output.
        r = subprocess.run(cmd, shell=True, cwd=wt, env=env, capture_output=True, timeout=300)
        return r.returncode == 0
    except Exception:
        return False
    finally:
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", wt], capture_output=True)


def mine_repo(repo, a, seen, stats):
    log = git(repo, "log", "--no-merges", "--pretty=%H%x1f%an%x1f%s%x1f%b%x1e")
    for rec in log.split("\x1e"):
        rec = rec.strip()
        if not rec:
            continue
        sha, _author, subj, body = (rec.split("\x1f") + ["", "", "", ""])[:4]
        stats["commits"] += 1
        if len(subj) < 12 or LOW_VALUE.match(subj) or subj.startswith("ai: checkpoint"):
            stats["low_value_msg"] += 1
            continue
        names = git(repo, "diff-tree", "--no-commit-id", "--name-status", "-r", "-M", sha, check=False).splitlines()
        files = []
        ok = True
        for n in names:
            st, *paths = n.split("\t")
            path = paths[-1]
            if st[0] not in "MA" or os.path.splitext(path)[1] not in LANG or SKIP_PATH.search(path):
                ok = False
                break
            files.append((st[0], path))
        if not ok or not files or len(files) > a.max_files:
            stats["file_filter"] += 1
            continue
        diff = git(repo, "show", "--format=", "-U0", sha, check=False)
        if SECRET.search(diff):
            stats["secret"] += 1
            continue
        user = [f"Task: {subj.strip()}" + (f"\n\n{body.strip()}" if body.strip() else ""), ""]
        resp = []
        total = 0
        for st, path in files:
            before = "" if st == "A" else show(repo, sha + "^", path)
            after = show(repo, sha, path)
            if after is None or before is None or SECRET.search(after):
                ok = False
                break
            if before == after:
                ok = False
                break
            lang = LANG[os.path.splitext(path)[1]]
            total += len(before) + len(after)
            user += [f"### {path}", fence(lang, before) if before else "(new file)", ""]
            resp += [f"### {path}", fence(lang, after), ""]
        if not ok or total > a.max_chars:
            stats["too_big_or_bad"] += 1
            continue
        if a.verify and not verify(repo, sha, a.verify):
            stats["verify_failed"] += 1
            continue
        ex = {"messages": [{"role": "system", "content": SYSTEM},
                           {"role": "user", "content": "\n".join(user).rstrip()},
                           {"role": "assistant", "content": "\n".join(resp).rstrip()}],
              "meta": {"repo": os.path.basename(repo), "commit": sha[:10]}}
        h = hashlib.sha1((ex["messages"][1]["content"] + ex["messages"][2]["content"]).encode()).hexdigest()
        if h in seen:
            stats["dupe"] += 1
            continue
        seen.add(h)
        stats["kept"] += 1
        yield ex
        if stats["kept"] >= a.limit:
            return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["mine"])
    ap.add_argument("--repo", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--verify", default="")
    ap.add_argument("--max-files", type=int, default=2)
    ap.add_argument("--max-chars", type=int, default=12000)
    ap.add_argument("--limit", type=int, default=2000)
    a = ap.parse_args()
    os.makedirs(os.path.join(AI_HOME, "tmp"), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    stats = dict(commits=0, low_value_msg=0, file_filter=0, secret=0, too_big_or_bad=0, verify_failed=0, dupe=0, kept=0)
    seen = set()
    train, valid = [], []
    for repo in a.repo:
        repo = os.path.abspath(repo)
        if not os.path.isdir(os.path.join(repo, ".git")):
            print(f"skip (not a git repo): {repo}")
            continue
        for ex in mine_repo(repo, a, seen, stats):
            bucket = int(hashlib.sha1(ex["meta"]["commit"].encode()).hexdigest(), 16) % 20
            (valid if bucket == 0 else train).append(ex)  # ~5% validation, stable per commit
    base = os.path.splitext(a.out)[0]
    for name, rows in (("train", train), ("valid", valid)):
        with open(f"{base}.{name}.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(stats))
    print(f"wrote {len(train)} train / {len(valid)} valid examples -> {base}.train.jsonl / .valid.jsonl")
    if len(train) < 300:
        print("WARNING: under ~300 examples. Fine-tuning will mostly teach style/format, not new skills; "
              "expect little or no benchmark gain. 1,000+ verified examples is a more useful start.")


if __name__ == "__main__":
    main()
