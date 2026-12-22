"""Safe coding-agent runner.

  agent.py --repo <path> --prompt "..." [--test "pytest -q"] [--hard] [--cloud] [--model m]
           [--no-retrieval] [--interactive] [--keep]

What it does, in order:
  1. refuses repos that are your home folder, a drive root or contain credentials folders
  2. creates a THROWAWAY git worktree on E:\\ai\\workspaces (your repo is never edited directly)
  3. git checkpoint commit BEFORE; router picks the model (local by default)
  4. runs Aider in a scrubbed environment: sandbox HOME, no secrets, no analytics, outbound
     network blocked for local models (dead proxy), shell-command suggestions off
  5. git checkpoint commit AFTER, secret scan of the diff, summary + merge instructions
Honest limit: this is a guard rail, not an OS sandbox. Aider's /run (if YOU type it) executes
with your user rights. For real isolation use a VM or a separate Windows user.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

from common import AI_HOME, ROOT, load_config, installed_models, resolve_test_cmd
import router
import ctx

SECRET_RX = re.compile(r"(sk-[A-Za-z0-9_\-]{20,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
                       r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:api[_-]?key|secret|token|password)\s*[=:]\s*['\"][^'\"\s]{16,}['\"])")
BAD_DIRS = {".ssh", ".aws", ".gnupg", ".azure", ".kube", "appdata"}
VENV_SCRIPTS = os.path.join(AI_HOME, "venv", "Scripts")
SANDBOX_HOME = os.path.join(AI_HOME, "sandbox-home")


def die(msg, code=2):
    print("REFUSED: " + msg, file=sys.stderr)
    sys.exit(code)


def git(*args, cwd=None, env=None, check=True):
    # always ignore core.autocrlf (user's or the repo's), or a worktree is checked out as CRLF and every checkpoint looks like a rewrite
    pre = ["-c", "core.autocrlf=false"]
    r = subprocess.run(["git", *pre, *args], cwd=cwd, env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        die(f"git {' '.join(args)} failed: {r.stderr.strip()[:300]}", 3)
    return r.stdout.strip()


def validate_repo(repo):
    repo = os.path.realpath(repo)
    home = os.path.realpath(os.path.expanduser("~"))
    if not os.path.isdir(os.path.join(repo, ".git")):
        die(f"{repo} is not a git repository (run `git init` and commit first)")
    if repo.rstrip("\\") == os.path.splitdrive(repo)[0] or repo == home or home.startswith(repo + os.sep):
        die("repo is your home folder, a drive root, or a parent of home")
    if any(p.lower() in BAD_DIRS for p in repo.split(os.sep)):
        die("repo path contains a credentials/app-data folder")
    if not git("rev-parse", "HEAD", cwd=repo, check=False):
        die("repo has no commits yet - commit something first")
    return repo


def project_tool_paths(repo=None):
    """Return repo-local Windows tool dirs that are commonly needed from a worktree.

    Venvs and node_modules are usually ignored by Git and therefore absent from the worktree,
    but their executables can still run against the worktree source via cwd.
    """
    if not repo:
        return []
    candidates = [
        os.path.join(repo, name, "Scripts") for name in (".venv", "venv", "env")
    ]
    candidates.append(os.path.join(repo, "node_modules", ".bin"))
    return [p for p in candidates if os.path.isdir(p)]


def scrubbed_env(local_only, extra_names=(), repo=None):
    git_dir = os.path.dirname(shutil.which("git") or "")
    os.makedirs(SANDBOX_HOME, exist_ok=True)
    gitcfg = os.path.join(SANDBOX_HOME, ".gitconfig")
    with open(gitcfg, "w") as f:
        f.write("[user]\n\tname = Local AI\n\temail = local-ai@localhost\n[safe]\n\tdirectory = *\n"
                "[core]\n\tautocrlf = false\n")
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    env = {
        "SystemRoot": sysroot, "windir": sysroot, "COMSPEC": os.path.join(sysroot, "System32", "cmd.exe"),
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        # User PATH contains toolchains (Node, Java, Rust, build tools) required by real repos.
        # The rest of the environment is still allow-listed, so API keys and user config vars stay out.
        # Put a repo venv first; otherwise use the pinned bench Python with pytest, then the Aider venv.
        "PATH": os.pathsep.join([*project_tool_paths(repo), os.path.join(AI_HOME, "agents", "venv-bench", "Scripts"),
                                  VENV_SCRIPTS, git_dir, os.path.join(sysroot, "System32"), os.environ.get("PATH", "")]),
        "HOME": SANDBOX_HOME, "USERPROFILE": SANDBOX_HOME, "APPDATA": SANDBOX_HOME, "LOCALAPPDATA": SANDBOX_HOME,
        "TEMP": os.path.join(AI_HOME, "tmp"), "TMP": os.path.join(AI_HOME, "tmp"),
        "GIT_CONFIG_GLOBAL": gitcfg, "GIT_TERMINAL_PROMPT": "0",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "DO_NOT_TRACK": "1",
        "OLLAMA_API_BASE": os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434"),
        "AIDER_ANALYTICS_DISABLE": "true", "LITELLM_LOCAL_MODEL_COST_MAP": "True", "LITELLM_LOG": "ERROR",
    }
    if local_only:  # any accidental outbound call dies instantly; loopback is exempt
        env.update({"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
                    "ALL_PROXY": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1,localhost,::1"})
    for n in extra_names:  # only the specific cloud vars for the chosen provider
        if os.environ.get(n):
            env[n] = os.environ[n]
    return env


def write_model_settings(path, model, num_ctx):
    with open(path, "w", encoding="utf-8") as f:
        # whole-file edits: Aider's own tests show small local models often break diff/search-replace blocks
        f.write(f"- name: ollama_chat/{model}\n  edit_format: whole\n  extra_params:\n    num_ctx: {num_ctx}\n    temperature: 0\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--prompt", default="")
    ap.add_argument("--test", default="", help="test command; Aider re-runs it and fixes failures")
    ap.add_argument("--hard", action="store_true")
    ap.add_argument("--cloud", action="store_true", help="prefer cloud for this task if enabled")
    ap.add_argument("--skill", default="", help="run a skill (tools/skills.py list) as extra instructions for the agent, on any model")
    ap.add_argument("--skill-budget", type=int, default=0, help="max tokens of skill text given to the model (0 = the skills.py default; auto routing passes 2000 so it fits an 8k-context local model)")
    ap.add_argument("--gateway", action="store_true",
                    help="send model calls through the local gateway (tools/gateway.py), which rotates free providers and falls back to local")
    ap.add_argument("--model", default="")
    ap.add_argument("--no-retrieval", action="store_true")
    ap.add_argument("--interactive", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--base", default="HEAD", help="start the worktree from this commit or branch (a session builds on its last turn)")
    a = ap.parse_args()

    cfg = load_config()
    repo = validate_repo(a.repo)
    a.test = resolve_test_cmd(a.test, repo)   # untracked .venv etc. are not in the worktree
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(repo))
    wt = os.path.join(AI_HOME, "workspaces", f"{name}-{ts}")
    branch = f"ai/{ts}"
    logdir = os.path.join(AI_HOME, "logs", "tasks", ts)
    os.makedirs(logdir, exist_ok=True)

    # --- routing -------------------------------------------------------------
    inst = installed_models(cfg)
    files_hint = 0
    if not a.no_retrieval and a.prompt and cfg["roles"]["embed"] in " ".join(inst):
        try:
            ctx.build_index(repo, cfg, verbose=False)
            hits = ctx.search(repo, a.prompt, k=3, cfg=cfg)
        except Exception as e:  # retrieval is optional
            print(f"retrieval skipped: {e}", file=sys.stderr)
            hits = []
    else:
        hits = []
    d = router.route(a.prompt, n_files=files_hint, hard=a.hard, force_cloud=a.cloud,
                     force_model=a.model or None, installed=inst, cfg=cfg)
    if not d["model"]:
        die("no model available - run scripts\\start.ps1 and pull a model")
    print(f"route: {d['tier']} -> {d['model']}  ({d['reason']})")
    if d["cloud"]:
        print("NOTE: this task will send prompts and file contents to the cloud provider.")

    # --- worktree + checkpoint ----------------------------------------------------
    sb_env = scrubbed_env(local_only=not d["cloud"],
                          extra_names=router.cloud_env_vars(d["model"], cfg) if d["cloud"] else (), repo=repo)
    gitenv = dict(sb_env)
    # create the worktree with the SAME git settings (autocrlf=false) the checkpoints use,
    # otherwise a user-level autocrlf=true checks files out as CRLF and the checkpoint commits that as a rewrite
    git("worktree", "add", "-b", branch, wt, a.base or "HEAD", cwd=repo, env=gitenv)
    try:  # keep tool noise (bytecode, aider caches) out of the diff
        exc = git("rev-parse", "--git-path", "info/exclude", cwd=wt, env=gitenv).strip()
        exc = exc if os.path.isabs(exc) else os.path.join(wt, exc)
        os.makedirs(os.path.dirname(exc), exist_ok=True)
        with open(exc, "a", encoding="utf-8") as f:
            f.write("\n__pycache__/\n*.pyc\n.aider*\n")
    except Exception as e:
        print(f"note: could not write exclude file: {e}", file=sys.stderr)
    before = git("commit", "--allow-empty", "-m", "ai: checkpoint BEFORE task - " + (a.prompt[:60] or "interactive"),
                 cwd=wt, env=gitenv) and git("rev-parse", "HEAD", cwd=wt, env=gitenv)
    ignore = os.path.join(logdir, ".aiderignore")
    with open(ignore, "w") as f:
        f.write(".env*\n*.pem\n*.key\nid_rsa*\n*secret*\n*credential*\n")

    # --- aider ---------------------------------------------------------------------
    settings = os.path.join(logdir, "model-settings.yml")
    model_arg = d["model"] if d["cloud"] else "ollama_chat/" + d["model"]
    use_local_settings = not d["cloud"]
    if a.gateway:
        keyf = os.path.join(AI_HOME, "run", "gateway-key.txt")
        if not os.path.exists(keyf):
            die("gateway has no key file yet: start it first (scripts\\start.ps1 -Gateway)")
        sb_env["OPENAI_API_BASE"] = "http://127.0.0.1:" + os.environ.get("AI_GATEWAY_PORT", "8787") + "/v1"
        sb_env["OPENAI_API_KEY"] = open(keyf).read().strip()
        model_arg = "openai/auto"
        with open(settings, "w", encoding="utf-8") as f:
            f.write("- name: openai/auto\n  edit_format: whole\n  extra_params:\n    temperature: 0\n")
        use_local_settings = False
        print("NOTE: --gateway: prompts and file contents may go to the free cloud providers you configured "
              "(never to training-tier providers unless AI_ALLOW_TRAINING_TIERS=1); with no keys it stays local.")
    elif not d["cloud"]:
        write_model_settings(settings, d["model"], cfg["num_ctx"]["strong" if d["tier"] == "local-strong" else "fast"])
    cmd = [os.path.join(VENV_SCRIPTS, "python.exe"), "-m", "aider", "--model", model_arg, "--no-check-update", "--analytics-disable",
           "--no-show-release-notes", "--no-suggest-shell-commands", "--no-detect-urls", "--no-gitignore",
           "--map-tokens", "1024", "--no-auto-commits", "--max-chat-history-tokens", "12000", "--aiderignore", ignore,
           "--chat-history-file", os.path.join(logdir, "chat.md"), "--input-history-file", os.path.join(logdir, "input.txt"),
           "--llm-history-file", os.path.join(logdir, "llm.log"), "--no-pretty"]
    if use_local_settings or a.gateway:
        cmd += ["--model-settings-file", settings]
    # Do not pass --test-cmd to Aider: Aider 0.86 runs it before the requested
    # --message-file task, sees the intentionally failing baseline, and starts a
    # second model run. The independent test below is authoritative and runs after
    # the edit in the same throwaway worktree.
    for h in hits:
        cmd += ["--file", h["file"]]
    if a.skill:
        import skills
        try:
            sf = os.path.join(logdir, "skill.md")
            with open(sf, "w", encoding="utf-8") as f:
                f.write(skills.load(a.skill, a.skill_budget or None))
        except KeyError:
            die("unknown skill: " + a.skill + " (see: python tools/skills.py list)")
        cmd += ["--read", sf]
    if a.prompt and not a.interactive:
        mf = os.path.join(logdir, "prompt.txt")
        with open(mf, "w", encoding="utf-8") as f:
            f.write(a.prompt)
        cmd += ["--message-file", mf, "--yes-always", "--no-stream"]
    t0 = time.time()
    rc = subprocess.call(cmd, cwd=wt, env=sb_env)
    secs = round(time.time() - t0, 1)

    # --- after: checkpoint, scan, summary ------------------------------------------
    git("add", "-A", cwd=wt, env=gitenv)
    if git("status", "--porcelain", cwd=wt, env=gitenv):
        git("commit", "-m", "ai: checkpoint AFTER task (uncommitted leftovers)", cwd=wt, env=gitenv)
    after = git("rev-parse", "HEAD", cwd=wt, env=gitenv)
    stat = git("diff", "--stat", before, after, cwd=wt, env=gitenv)
    patch = subprocess.run(["git", "diff", before, after], cwd=wt, env=gitenv, capture_output=True, text=True).stdout
    secrets = sorted({m.group(0)[:12] + "..." for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++")
                      for m in [SECRET_RX.search(l)] if m})
    tests_passed = None   # None = no test command given; otherwise we re-run it ourselves on the final tree
    if a.test:
        try:
            tp = subprocess.run(a.test, shell=True, cwd=wt, env=sb_env, capture_output=True, text=True, timeout=600)  # user-typed test command, runs in the throwaway worktree
            tests_passed = tp.returncode == 0
            print("\n=== final test run:", "PASSED" if tests_passed else "FAILED", "===")
            if not tests_passed:
                print((tp.stdout + tp.stderr)[-600:])
        except subprocess.TimeoutExpired:
            tests_passed = False
            print("\n=== final test run: TIMEOUT ===")
    summary = {"ok": rc == 0 and tests_passed is not False, "tests_passed": tests_passed, "exit": rc, "seconds": secs, "route": d, "branch": branch, "worktree": wt,
               "before": before[:10], "after": after[:10], "changed": bool(stat), "diffstat": stat,
               "possible_secrets": secrets, "retrieved": [h["file"] for h in hits], "logdir": logdir,
               "merge": f'git -C "{repo}" merge {branch}', "review": f'git -C "{repo}" diff HEAD...{branch}'}
    with open(os.path.join(logdir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print("\n=== task finished ===")
    print(stat or "(no file changes)")
    if secrets:
        print("WARNING: diff may contain secrets:", secrets, "- do NOT merge before checking.")
    print("review :", summary["review"])
    print("merge  :", summary["merge"])
    print("RESULT:" + json.dumps(summary))
    return rc


if __name__ == "__main__":
    sys.exit(main())
