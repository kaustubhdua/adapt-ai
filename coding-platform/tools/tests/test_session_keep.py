"""Code session: each turn can start from the previous turn's branch, and Keep merges a finished task into the user's folder."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import server as S, taskstore  # noqa: E402

G = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]


def repo():
    d = tempfile.mkdtemp()
    open(os.path.join(d, "a.py"), "w").write("x = 1\n")
    for c in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run(G + c, cwd=d, check=True)
    return d


def branch_with_change(d, name, text):
    wt = tempfile.mkdtemp() + "/wt"
    subprocess.run(G + ["worktree", "add", "-q", "-b", name, wt, "HEAD"], cwd=d, check=True)
    open(os.path.join(wt, "a.py"), "w").write(text)
    subprocess.run(G + ["commit", "-qam", "change"], cwd=wt, check=True)


class Session(unittest.TestCase):
    def setUp(self):
        self.old = (S._STORE["s"], S._launch, S.safe_repo)
        S._STORE["s"] = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        self.launched = []
        S._launch = lambda tid, cmd, log, meta: self.launched.append(cmd)
        S.safe_repo = lambda r: r

    def tearDown(self):
        S._STORE["s"], S._launch, S.safe_repo = self.old

    def finished(self, d, branch):
        st = S.store()
        tid = st.create("auto", "change a", repo=d, agent="auto")
        st.transition(tid, "EXECUTING", "run")
        st.transition(tid, "COMPLETED", "done", result={"ok": True, "branch": branch})
        return tid

    def test_turn_starts_from_the_previous_branch(self):
        d = repo()
        branch_with_change(d, "ai/turn1", "x = 2\n")
        S.start_task({"repo": d, "prompt": "add a docstring to a.py", "agent": "auto", "base": "ai/turn1"})
        cmd = self.launched[-1]
        self.assertEqual(cmd[cmd.index("--base") + 1], "ai/turn1")
        S.start_task({"repo": d, "prompt": "add a docstring to a.py", "agent": "auto"})
        self.assertNotIn("--base", self.launched[-1])          # no base: plain HEAD, as before

    def test_base_must_exist_and_be_a_plain_ref(self):
        d = repo()
        for bad in ("nope", "--upload-pack=x", "main..ai"):
            with self.assertRaises(ValueError):
                S.start_task({"repo": d, "prompt": "add a docstring to a.py", "agent": "auto", "base": bad})
        self.assertEqual(self.launched, [])

    def test_keep_merges_into_the_checked_out_branch(self):
        d = repo()
        branch_with_change(d, "ai/turn1", "x = 2\n")
        r = S.keep_task(self.finished(d, "ai/turn1"))
        self.assertEqual((r["merged"], r["into"], r["fast_forward"]), (True, "main", True))
        self.assertEqual(open(os.path.join(d, "a.py")).read(), "x = 2\n")
        self.assertFalse(S.keep_task(self.finished(d, "ai/turn1"))["merged"])    # already there

    def test_keep_refuses_uncommitted_work_and_running_tasks(self):
        d = repo()
        branch_with_change(d, "ai/turn1", "x = 2\n")
        open(os.path.join(d, "a.py"), "w").write("x = 99\n")          # the user's own unsaved edit
        with self.assertRaises(ValueError):
            S.keep_task(self.finished(d, "ai/turn1"))
        self.assertEqual(open(os.path.join(d, "a.py")).read(), "x = 99\n")
        st = S.store()
        tid = st.create("auto", "p", repo=d, agent="auto"); st.transition(tid, "EXECUTING", "run")
        with self.assertRaises(ValueError):
            S.keep_task(tid)


if __name__ == "__main__":
    unittest.main()
