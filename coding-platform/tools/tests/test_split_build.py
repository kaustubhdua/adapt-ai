"""Multi-module builds: model-free plan from tests, test command usable in worktrees, Aider fix loop, engine routing."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import common, orchestrator as O, taskstore  # noqa: E402

TASK = "Fill in pkg/core.py, pkg/report.py and pkg/web.py so the tests pass, as described in README.md."


def project():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "pkg")); os.makedirs(os.path.join(d, "tests"))
    for m in ("core", "report", "web"):
        open(os.path.join(d, "pkg", m + ".py"), "w").write('"""stub"""\n')
    open(os.path.join(d, "tests", "test_core.py"), "w").write("from pkg.core import Thing\n")
    open(os.path.join(d, "tests", "test_report.py"), "w").write("from pkg.core import Thing\nfrom pkg.report import summary\n")
    open(os.path.join(d, "tests", "test_web.py"), "w").write("import pkg.report\nfrom pkg import web\n")
    open(os.path.join(d, "README.md"), "w").write("spec\n")
    open(os.path.join(d, ".gitignore"), "w").write(".venv/\n")
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(g + ["init", "-q"], cwd=d, check=True); subprocess.run(g + ["add", "-A"], cwd=d, check=True)
    subprocess.run(g + ["commit", "-qm", "x"], cwd=d, check=True)
    return d


class PlanFromTests(unittest.TestCase):
    def test_order_from_test_imports(self):
        p = O.plan_from_tests(TASK, project())
        by = {s["id"]: s for s in p["subtasks"]}
        self.assertEqual(by["core"]["depends_on"], [])
        self.assertEqual(by["report"]["depends_on"], ["core"])
        self.assertEqual(by["web"]["depends_on"], ["report"])
        self.assertEqual(by["report"]["test_file"], "tests/test_report.py")
        self.assertIn("README.md", by["web"]["read"]); self.assertIn("pkg/report.py", by["web"]["read"])
        self.assertEqual([[s["id"] for s in w] for w in O.layers(O.validate_plan(p))], [["core"], ["report"], ["web"]])

    def test_needs_two_named_source_files(self):
        d = project()
        self.assertIsNone(O.plan_from_tests("Fix pkg/core.py", d))
        self.assertIsNone(O.plan_from_tests("Fix tests/test_core.py and tests/test_web.py", d))   # tests are not modules
        self.assertIsNone(O.plan_from_tests("Edit a.py and b.py", d))                             # files must exist


class ResolveTestCmd(unittest.TestCase):
    def test_untracked_env_path_points_at_repo(self):
        d = project()
        os.makedirs(os.path.join(d, ".venv", "Scripts"))
        open(os.path.join(d, ".venv", "Scripts", "python.exe"), "w").close()
        out = common.resolve_test_cmd(r".venv\Scripts\python -m pytest -q", d)
        self.assertTrue(out.startswith('"' + os.path.realpath(d)), out)
        self.assertTrue(out.endswith(" -m pytest -q"))

    def test_tracked_paths_and_programs_unchanged(self):
        d = project()
        self.assertEqual(common.resolve_test_cmd("pytest -q", d), "pytest -q")
        self.assertEqual(common.resolve_test_cmd("tests/test_core.py", d), "tests/test_core.py")   # tracked: worktree's own copy
        self.assertEqual(common.resolve_test_cmd("missing/bin/x --y", d), "missing/bin/x --y")


class FixLoop(unittest.TestCase):
    def test_failure_output_goes_back_to_aider_until_tests_pass(self):
        import agents, auto
        calls, results = [], iter([(1, "E  assert 1 == 2"), (0, "1 passed")])
        saved = (agents.build, auto.run_cmd, auto._run_shell)
        agents.build = lambda aid, model, msg: (["aider", "--message", msg], {})
        auto.run_cmd = lambda argv, wt, env, left, clean_env=False: calls.append(argv) or (0, "edited")
        auto._run_shell = lambda cmd, wt, env=None: next(results)
        try:
            sub = {"id": "core", "prompt": "do it", "files": ["pkg/core.py"], "read": ["README.md", "tests/test_core.py"],
                   "test_file": "tests/test_core.py", "test_cmd": "pytest tests/test_core.py"}
            rc, log = O.aider_runner(sub, tempfile.mkdtemp(), "m", 600)
        finally:
            agents.build, auto.run_cmd, auto._run_shell = saved
        self.assertEqual(len(calls), 2)
        self.assertIn("pkg/core.py", calls[0]); self.assertIn("--read", calls[0])
        self.assertIn("assert 1 == 2", calls[1][2])               # the second message carries the failure
        self.assertIn("tests passed", log.replace("test passed", "tests passed"))


class KeepBest(unittest.TestCase):
    def test_a_worse_round_is_rolled_back(self):
        import agents, auto
        wt = tempfile.mkdtemp(); os.makedirs(os.path.join(wt, "pkg"))
        path = os.path.join(wt, "pkg", "core.py")
        rounds = iter(["v0", "v1", "v2"])
        seen_before = []
        scores = iter([(1, "1 failed, 3 passed"), (1, "3 failed, 1 passed"), (1, "2 failed, 2 passed")])
        saved = (agents.build, auto.run_cmd, auto._run_shell)

        def fake_run(argv, cwd, env, left, clean_env=False):
            seen_before.append(open(path).read() if os.path.exists(path) else None)
            open(path, "w").write(next(rounds)); return 0, "edited"
        agents.build = lambda aid, model, msg: (["aider"], {})
        auto.run_cmd = fake_run
        auto._run_shell = lambda cmd, wt_, env=None: next(scores)
        try:
            sub = {"id": "core", "prompt": "p", "files": ["pkg/core.py"], "test_cmd": "pytest", "test_file": "t.py"}
            rc, log = O.aider_runner(sub, wt, "m", 600)
        finally:
            agents.build, auto.run_cmd, auto._run_shell = saved
        self.assertEqual(open(path).read(), "v0")                 # round 0 had the most passing tests
        self.assertEqual(seen_before, [None, "v0", "v0"])          # round 2 started from round 0, not round 1's regression
        self.assertEqual(sub["_tests"], {"passed": False, "passed_count": 3, "failing": 1, "round": 0})
        self.assertIn("kept round 0", log)


class TimeLimit(unittest.TestCase):
    def test_a_round_cut_off_keeps_the_tested_round(self):
        import agents, auto
        wt = tempfile.mkdtemp(); os.makedirs(os.path.join(wt, "pkg"))
        path = os.path.join(wt, "pkg", "core.py")
        results = iter([(0, "v0"), (None, "v1-partial")])
        saved = (agents.build, auto.run_cmd, auto._run_shell)

        def fake_run(argv, cwd, env, left, clean_env=False):
            rc, text = next(results)
            open(path, "w").write(text); return rc, "out"
        agents.build = lambda aid, model, msg: (["aider"], {})
        auto.run_cmd = fake_run
        auto._run_shell = lambda cmd, wt_, env=None: (1, "1 failed, 2 passed")
        try:
            sub = {"id": "core", "prompt": "p", "files": ["pkg/core.py"], "test_cmd": "pytest"}
            rc, log = O.aider_runner(sub, wt, "m", 600)
        finally:
            agents.build, auto.run_cmd, auto._run_shell = saved
        self.assertEqual(rc, 0)                                  # merged as done, not dropped as a timeout
        self.assertEqual(open(path).read(), "v0")
        self.assertIn("stopped by the time limit", log)

    def test_first_round_timeout_is_still_a_timeout(self):
        import agents, auto
        saved = (agents.build, auto.run_cmd)
        agents.build = lambda aid, model, msg: (["aider"], {})
        auto.run_cmd = lambda argv, cwd, env, left, clean_env=False: (None, "")
        try:
            rc, _ = O.aider_runner({"id": "c", "prompt": "p", "files": ["a.py"], "test_cmd": "pytest"}, tempfile.mkdtemp(), "m", 600)
        finally:
            agents.build, auto.run_cmd = saved
        self.assertIsNone(rc)


class ExternalTask(unittest.TestCase):
    def test_records_into_the_engines_task(self):
        d = project()
        st = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        tid = st.create("orchestrated", TASK, repo=d, agent="orchestrator")
        st.transition(tid, "EXECUTING", "agent started")

        def runner(sub, wt, model, timeout):
            with open(os.path.join(wt, sub["files"][0]), "a") as f:
                f.write("X = 1\n")
            return 0, "ok"
        res = O.run(TASK, d, "tests", runner=runner, store=st, parallel=1, task_id=tid)
        self.assertTrue(res["ok"]); self.assertEqual(res["branch"], res["integration_branch"])
        t = st.get(tid)
        self.assertEqual(t["state"], "EXECUTING")                 # the engine sets the final state, not the orchestrator
        self.assertEqual(len(st.list()), 1)                       # no second task created
        self.assertTrue(any(c["label"] == "subtask web: done" for c in t["checkpoints"]))
        self.assertTrue(any("plan accepted (tests)" in e["message"] for e in t["events"]))


class EngineRouting(unittest.TestCase):
    def test_multi_module_task_goes_to_the_orchestrator(self):
        import server as S
        d = project()
        old = (S._STORE["s"], S._launch, S.safe_repo)
        S._STORE["s"] = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        launched = []
        S._launch = lambda tid, cmd, log, meta: launched.append(cmd)
        S.safe_repo = lambda r: r
        try:
            r = S.start_task({"repo": d, "prompt": TASK, "test": "pytest -q"})
            self.assertEqual((r["mode"], [s["id"] for s in r["subtasks"]]), ("split", ["core", "report", "web"]))
            self.assertIn("orchestrator.py", launched[0][2]); self.assertIn("--task-id", launched[0])
            r2 = S.start_task({"repo": d, "prompt": TASK, "split": "off"})
            self.assertNotEqual(r2.get("mode"), "split")
        finally:
            S._STORE["s"], S._launch, S.safe_repo = old


if __name__ == "__main__":
    unittest.main()
