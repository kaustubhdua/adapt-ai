"""agent.git() must ignore core.autocrlf so worktrees are checked out with LF (regression: whole-file fake rewrites)."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import agent  # noqa: E402


def run(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


class AutoCrlfTest(unittest.TestCase):
    def test_worktree_is_lf_even_if_repo_sets_autocrlf_true(self):
        with tempfile.TemporaryDirectory() as d:
            repo = os.path.join(d, "r"); os.makedirs(repo)
            run("init", "-q", cwd=repo)
            run("config", "user.name", "t", cwd=repo); run("config", "user.email", "t@t", cwd=repo)
            run("config", "core.autocrlf", "false", cwd=repo)
            with open(os.path.join(repo, "a.py"), "wb") as f:
                f.write(b"x = 1\ny = 2\n")
            run("add", ".", cwd=repo); run("commit", "-qm", "init", cwd=repo)
            run("config", "core.autocrlf", "true", cwd=repo)       # what made worktrees come out as CRLF
            wt = os.path.join(d, "w")
            agent.git("worktree", "add", "-b", "probe", wt, "HEAD", cwd=repo)
            self.assertNotIn(b"\r\n", open(os.path.join(wt, "a.py"), "rb").read())


if __name__ == "__main__":
    unittest.main()
