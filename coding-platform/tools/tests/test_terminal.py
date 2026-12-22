"""Guarded terminal: refused and confirm-only commands, repo scoping, time limit, scrubbed environment."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import terminal as T  # noqa: E402


def repo():
    d = tempfile.mkdtemp()
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(g + ["init", "-q"], cwd=d, check=True)
    open(os.path.join(d, "a.txt"), "w").write("hello\n")
    subprocess.run(g + ["add", "-A"], cwd=d, check=True); subprocess.run(g + ["commit", "-qm", "x"], cwd=d, check=True)
    return d


class Classify(unittest.TestCase):
    def test_refused(self):
        for c in ("set", "env", "Get-ChildItem env:", "type .env", "cat .env.local", "cat ~/.ssh/id_rsa", "cmdkey /list",
                  "echo $env:GROQ_API_KEY", "type gateway-key.txt", ""):
            self.assertEqual(T.classify(c), "refused", c)

    def test_needs_confirmation(self):
        for c in ("rm -rf build", "Remove-Item -Recurse dist", "git push --force", "git push -f origin x", "git reset --hard HEAD~1",
                  "git clean -fdx", "del /s /q *.tmp", "rmdir /s out", "format d:", "git branch -D old"):
            self.assertEqual(T.classify(c), "confirm", c)

    def test_ordinary(self):
        for c in ("git status", "python -m pytest -q", "npm test", "dir", "git log --oneline -5", "echo hi"):
            self.assertEqual(T.classify(c), "ok", c)


class Run(unittest.TestCase):
    def setUp(self):
        os.environ["KD_TERMINAL_SKIP_REPO_CHECK"] = "1"   # temp folders live under AppData on Windows, which validate_repo refuses
        self.repo = repo()

    def tearDown(self):
        os.environ.pop("KD_TERMINAL_SKIP_REPO_CHECK", None)

    def test_runs_in_the_repo(self):
        r = T.run(self.repo, "git status --short; echo done", timeout=60)
        self.assertEqual(r["exit"], 0)
        self.assertIn("done", r["output"])

    def test_confirmation_required_then_allowed(self):
        with self.assertRaises(ValueError):
            T.run(self.repo, "Remove-Item -Recurse -Force nothing_here")
        r = T.run(self.repo, "Remove-Item -Recurse -Force nothing_here -ErrorAction SilentlyContinue; echo ok", confirm=True, timeout=60)
        self.assertTrue(r["needed_confirm"])

    def test_refused_never_runs(self):
        with self.assertRaises(PermissionError):
            T.run(self.repo, "Get-ChildItem env:")

    def test_timeout_kills(self):
        r = T.run(self.repo, "Start-Sleep -Seconds 30", timeout=2)
        self.assertTrue(r["timed_out"])
        self.assertLess(r["seconds"], 20)

    def test_environment_is_scrubbed(self):
        os.environ["KD_PROBE_VALUE"] = "should-not-leak-123"
        try:
            r = T.run(self.repo, "if ($env:KD_PROBE_VALUE) { 'LEAK' } else { 'clean' }", timeout=60)
        finally:
            os.environ.pop("KD_PROBE_VALUE")
        self.assertIn("clean", r["output"])

    def test_repo_check_applies_by_default(self):
        os.environ.pop("KD_TERMINAL_SKIP_REPO_CHECK")
        with self.assertRaises(SystemExit):
            T.run(os.path.expanduser("~"), "dir")


if __name__ == "__main__":
    unittest.main()
