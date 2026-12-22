"""Read-only file browsing stays inside the repo and hides secrets; task diffs show what a task's branch changed."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import server as S  # noqa: E402
import taskstore  # noqa: E402

G = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]


class Files(unittest.TestCase):
    def setUp(self):
        self.repo = os.path.realpath(tempfile.mkdtemp())
        for rel, text in {"src/app.py": "print('hi')\n", ".env": "KEY=secret\n", "src/token.txt": "t\n", "README.md": "# r\n"}.items():
            p = os.path.join(self.repo, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", newline="\n") as f:
                f.write(text)
        subprocess.run(G + ["init", "-q"], cwd=self.repo, check=True)
        subprocess.run(G + ["add", "README.md", "src/app.py"], cwd=self.repo, check=True)
        subprocess.run(G + ["commit", "-qm", "base"], cwd=self.repo, check=True)
        self.old = S.safe_repo
        S.safe_repo = lambda r: self.repo

    def tearDown(self):
        S.safe_repo = self.old

    def test_list_hides_git_and_secrets(self):
        names = [e["name"] for e in S.files_api({"repo": self.repo})["entries"]]
        self.assertEqual(names, ["src", "README.md"])
        self.assertEqual([e["name"] for e in S.files_api({"repo": self.repo, "path": "src"})["entries"]], ["app.py"])

    def test_read_file(self):
        self.assertEqual(S.files_api({"repo": self.repo, "path": "src/app.py"})["text"], "print('hi')\n")

    def test_refuses_escape_git_and_secret_paths(self):
        for bad in ("../", "..\\..\\Windows", ".git/config", ".env", "src/token.txt"):
            with self.assertRaises(ValueError, msg=bad):
                S.files_api({"repo": self.repo, "path": bad})

    def test_task_diff(self):
        st = S._STORE["s"]
        S._STORE["s"] = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        try:
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, text=True).stdout.strip()
            subprocess.run(G + ["checkout", "-q", "-b", "ai/x"], cwd=self.repo, check=True)
            with open(os.path.join(self.repo, "src", "app.py"), "w", newline="\n") as f:
                f.write("print('hello')\n")
            subprocess.run(G + ["commit", "-qam", "change"], cwd=self.repo, check=True)
            tid = S.store().create("aider", "x", repo=self.repo)
            S.store().transition(tid, "EXECUTING")
            S.store().transition(tid, "COMPLETED", result={"ok": True, "before": base[:10], "branch": "ai/x"}, branch="ai/x")
            d = S.task_diff(tid)
            self.assertIn("-print('hi')", d["diff"])
            self.assertIn("+print('hello')", d["diff"])
            no = S.store().create("aider", "y", repo=self.repo)
            with self.assertRaises(ValueError):
                S.task_diff(no)
        finally:
            S._STORE["s"] = st


if __name__ == "__main__":
    unittest.main()
