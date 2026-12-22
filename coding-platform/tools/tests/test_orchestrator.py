"""Orchestrator: parallel subtasks in isolated worktrees, file ownership, ordered merges, conflict detection, state history."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import orchestrator as O  # noqa: E402
import taskstore  # noqa: E402

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]


def make_repo():
    d = tempfile.mkdtemp()
    subprocess.run(GIT + ["init", "-q"], cwd=d, check=True)
    open(os.path.join(d, "shared.py"), "w", newline="\n").write("VALUE = 0\n")
    subprocess.run(GIT + ["add", "-A"], cwd=d, check=True)
    subprocess.run(GIT + ["commit", "-qm", "base"], cwd=d, check=True)
    return d


def writer(edits):
    """A fake agent: writes the given {file: text} for its subtask id. Isolates the orchestrator from model behaviour."""
    def run(sub, wt, model, timeout):
        for f, text in edits.get(sub["id"], {}).items():
            p = os.path.join(wt, f)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w", newline="\n").write(text)
        return 0, "done"
    return run


class Orchestrator(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.store = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        self.old_home = O.AI_HOME
        O.AI_HOME = tempfile.mkdtemp()

    def tearDown(self):
        O.AI_HOME = self.old_home

    def go(self, plan, edits, test="", test_runner=None):
        return O.run("build it", self.repo, plan, test=test, parallel=2, runner=writer(edits),
                     test_runner=test_runner, store=self.store)

    def test_parallel_subtasks_merge_and_tests_pass(self):
        plan = {"subtasks": [{"id": "api", "role": "backend", "prompt": "api", "files": ["api.py"]},
                             {"id": "ui", "role": "frontend", "prompt": "ui", "files": ["ui.js"]}]}
        seen = {}
        def tests(cmd, wt):
            seen["files"] = sorted(os.listdir(wt))
            return 0, "2 passed"
        cur = lambda: subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=self.repo, capture_output=True, text=True).stdout.strip()
        before = cur()
        res = self.go(plan, {"api": {"api.py": "def f(): return 1\n"}, "ui": {"ui.js": "export const x = 1\n"}}, "pytest", tests)
        self.assertTrue(res["ok"], res)
        self.assertIn("api.py", seen["files"]); self.assertIn("ui.js", seen["files"])
        t = self.store.get(res["task_id"])
        self.assertEqual([e["state"] for e in t["events"]], ["QUEUED", "PLANNING", "ASSIGNED", "EXECUTING", "TESTING", "COMPLETED"])
        self.assertEqual(cur(), before)              # the owner's branch is untouched

    def test_same_file_owners_never_share_a_wave(self):
        subs = O.validate_plan({"subtasks": [{"id": "a", "prompt": "x", "files": ["shared.py"]},
                                             {"id": "b", "prompt": "y", "files": ["shared.py"]},
                                             {"id": "c", "prompt": "z", "files": ["other.py"]}]})
        waves = [[s["id"] for s in w] for w in O.layers(subs)]
        self.assertEqual(waves, [["a", "c"], ["b"]])

    def test_conflicting_edits_are_detected_not_merged(self):
        plan = {"subtasks": [{"id": "one", "prompt": "x"}, {"id": "two", "prompt": "y"}]}   # no ownership declared
        res = self.go(plan, {"one": {"shared.py": "VALUE = 1\n"}, "two": {"shared.py": "VALUE = 2\n"}})
        statuses = sorted(m["status"] for m in res["subtasks"])
        self.assertEqual(statuses, ["conflict", "done"])
        self.assertFalse(res["ok"])
        self.assertEqual(self.store.get(res["task_id"])["state"], "FAILED")

    def test_changes_outside_ownership_are_flagged(self):
        plan = {"subtasks": [{"id": "api", "prompt": "x", "files": ["api.py"]}]}
        res = self.go(plan, {"api": {"api.py": "x = 1\n", "secret_extra.py": "y = 2\n"}})
        self.assertEqual(res["subtasks"][0]["outside_ownership"], ["secret_extra.py"])

    def test_dependencies_see_earlier_work(self):
        plan = {"subtasks": [{"id": "model", "prompt": "x", "files": ["model.py"]},
                             {"id": "api", "prompt": "y", "files": ["api.py"], "depends_on": ["model"]}]}
        def run(sub, wt, model, timeout):
            if sub["id"] == "api":
                assert os.path.exists(os.path.join(wt, "model.py")), "dependency's work missing"
            open(os.path.join(wt, sub["id"] + ".py"), "w").write("ok = 1\n")
            return 0, ""
        res = O.run("t", self.repo, plan, runner=run, store=self.store)
        self.assertTrue(res["ok"], res)

    def test_plan_validation(self):
        for bad in ({}, {"subtasks": []}, {"subtasks": [{"id": "a"}]},
                    {"subtasks": [{"id": "a", "prompt": "x", "files": ["../escape.py"]}]},
                    {"subtasks": [{"id": "a", "prompt": "x", "depends_on": ["b"]}, {"id": "b", "prompt": "y", "depends_on": ["a"]}]}):
            with self.assertRaises(ValueError):
                O.validate_plan(bad)

    def test_agent_that_changes_nothing_fails_the_task(self):
        res = self.go({"subtasks": [{"id": "noop", "prompt": "x"}]}, {})
        self.assertEqual(res["subtasks"][0]["status"], "no-change")
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()


class Dependencies(unittest.TestCase):
    def test_dependents_of_a_failed_subtask_are_skipped(self):
        repo = make_repo()
        st = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        old = O.AI_HOME; O.AI_HOME = tempfile.mkdtemp()
        ran = []
        def run(sub, wt, model, timeout):
            ran.append(sub["id"])
            if sub["id"] == "base":
                return None, "timed out"            # like an agent hitting its time limit with no committed work
            open(os.path.join(wt, sub["id"] + ".py"), "w").write("x = 1\n")
            return 0, ""
        try:
            plan = {"subtasks": [{"id": "base", "prompt": "x", "files": ["base.py"]},
                                 {"id": "user", "prompt": "y", "files": ["user.py"], "depends_on": ["base"]}]}
            res = O.run("t", repo, plan, runner=run, store=st)
        finally:
            O.AI_HOME = old
        self.assertEqual(ran, ["base"])
        by = {m["subtask"]: m for m in res["subtasks"]}
        self.assertEqual(by["user"]["status"], "skipped")
        self.assertFalse(res["ok"])


class PlannerReviewer(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.store = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        self.old = O.AI_HOME; O.AI_HOME = tempfile.mkdtemp()

    def tearDown(self):
        O.AI_HOME = self.old

    def test_model_plan_is_used(self):
        plan = {"subtasks": [{"id": "x", "prompt": "make x", "files": ["x.py"]}]}
        res = O.run("t", self.repo, "auto", planner=lambda t, r, m: plan, runner=writer({"x": {"x.py": "x = 1\n"}}), store=self.store)
        self.assertEqual((res["planned_by"], res["ok"]), ("model", True))

    def test_planner_failure_falls_back_to_one_subtask(self):
        def bad(t, r, m):
            raise ValueError("no JSON")
        res = O.run("t", self.repo, "auto", planner=bad, runner=writer({"all": {"all.py": "y = 1\n"}}), store=self.store)
        self.assertTrue(res["planned_by"].startswith("fallback"))
        self.assertEqual([m["subtask"] for m in res["subtasks"]], ["all"])

    def test_review_recorded_and_can_block(self):
        plan = {"subtasks": [{"id": "x", "prompt": "make x", "files": ["x.py"]}]}
        seen = {}
        def reviewer(diff, task, model):
            seen["diff"] = diff
            return {"verdict": "changes", "issues": [{"file": "x.py", "severity": "high", "note": "no input validation"}]}
        res = O.run("t", self.repo, plan, runner=writer({"x": {"x.py": "x = 1\n"}}), store=self.store, reviewer=reviewer)
        self.assertIn("x.py", seen["diff"])
        self.assertTrue(res["ok"])                                 # advisory by default
        self.assertEqual(res["code_review"]["verdict"], "changes")
        res = O.run("t", self.repo, plan, runner=writer({"x": {"x.py": "x = 2\n"}}), store=self.store, reviewer=reviewer, require_review=True)
        self.assertFalse(res["ok"])
        t = self.store.get(res["task_id"])
        self.assertIn("REVIEWING", [e["state"] for e in t["events"]])
        self.assertEqual(t["error"], "review asked for changes")

    def test_review_parses_model_json_and_survives_garbage(self):
        ok = O.review("diff", "t", ask=lambda p, m, t: 'Sure: {"verdict": "approve", "issues": [{"file": "a", "severity": "low", "note": "n"}, {"bad": 1}]}')
        self.assertEqual((ok["verdict"], len(ok["issues"])), ("approve", 1))
        self.assertEqual(O.review("diff", "t", ask=lambda p, m, t: "no idea")["verdict"], "unknown")
