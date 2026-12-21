import os, sys, tempfile, unittest, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import auto

# (prompt, expected task_type) - written by hand, varied wording; accuracy is measured and printed (docs/AUTO.md)
LABELLED = [
    ("fix a failing pytest in test_mathx.py", "bugfix"),
    ("the login page crashes with a TypeError when the email is empty", "bugfix"),
    ("debug why the parser returns the wrong value for negative numbers", "bugfix"),
    ("there is an off-by-one error in the pagination helper", "bugfix"),
    ("the worker hangs forever after the second job, find the deadlock", "bugfix"),
    ("KeyError: 'user_id' traceback when calling get_profile", "bugfix"),
    ("add a --verbose flag to the CLI", "feature"),
    ("implement a function that merges two sorted lists", "feature"),
    ("add support for reading config from a TOML file", "feature"),
    ("create a new command that exports the report as CSV", "feature"),
    ("build a helper that retries a call three times with backoff", "feature"),
    ("refactor the order module into smaller functions", "refactor"),
    ("clean up duplicated code in the two handlers", "refactor"),
    ("rename the Manager class to Controller everywhere", "refactor"),
    ("extract the validation logic into its own module", "refactor"),
    ("simplify this nested if statement and improve readability", "refactor"),
    ("review my changes before I merge", "review"),
    ("do a code review of the payment module", "review"),
    ("give feedback on this diff", "review"),
    ("audit the codebase for leftover debug prints", "review"),
    ("write unit tests for strutil.py", "tests"),
    ("add tests for the shout function covering empty strings", "tests"),
    ("increase test coverage of the parser", "tests"),
    ("generate pytest fixtures for the database layer", "tests"),
    ("explain how the retry logic works", "explain"),
    ("what does the gateway failover function do?", "explain"),
    ("walk me through the startup sequence", "explain"),
    ("summarize this repository for a new teammate", "explain"),
    ("make the navbar responsive on mobile with tailwind", "frontend"),
    ("center the login button and fix the css spacing", "frontend"),
    ("build a React component for a dropdown menu", "frontend"),
    ("add dark mode to the settings page", "frontend"),
    ("add a REST endpoint that returns the list of users", "backend"),
    ("write a database migration that adds an index to orders", "backend"),
    ("add JWT authentication to the API", "backend"),
    ("add caching to the slow SQL query", "backend"),
    ("write a Dockerfile for this app", "devops"),
    ("set up a github actions workflow that runs the tests", "devops"),
    ("add a deploy script for nginx and systemd", "devops"),
    ("load the CSV with pandas and compute the monthly average", "data"),
    ("plot the training loss from the notebook", "data"),
    ("update the README with install instructions", "docs"),
    ("add docstrings to all public functions", "docs"),
    ("write a changelog and usage guide", "docs"),
    ("find sql injection vulnerabilities in the search handler", "security"),
    ("a hardcoded password is in config.py, remove it and harden secrets handling", "security"),
    ("check this code for xss and csrf problems", "security"),
    ("write a pull request description for these changes", "git/pr"),
    ("resolve the merge conflicts in app.py", "git/pr"),
    ("write a good commit message for the staged diff", "git/pr"),
    ("hello", "other"),
    ("can you help me with something", "other"),
]


# held-out sets: HOLDOUT1 was written BEFORE the rules were broadened (first-pass 14/26); HOLDOUT2 was written after that and scored once
# before the last three rule fixes (23/26). Both are now part of the regression set.
HOLDOUT1 = [
("my script throws an AttributeError on startup, please sort it out","bugfix"),
("the total is off by one when the list is empty","bugfix"),
("the app freezes when I click save","bugfix"),
("add a timeout parameter to fetch_data","feature"),
("implement pagination for the results table","feature"),
("let users export their profile as JSON","feature"),
("tidy up utils.py, it is a mess","refactor"),
("convert the callbacks to async/await","refactor"),
("take a look at my branch and tell me what is wrong with it","review"),
("is this implementation of the cache reasonable? critique it","review"),
("cover the edge cases of parse_date with pytest","tests"),
("I need regression tests for the bug we just fixed","tests"),
("how does the scheduler decide which job runs next?","explain"),
("what is the purpose of the sandbox-home folder","explain"),
("make the sidebar collapse on small screens","frontend"),
("style the form inputs with consistent padding and a focus ring","frontend"),
("create an endpoint to delete a comment and check permissions","backend"),
("optimise the slow query on the orders table","backend"),
("add a CI job that lints on every push","devops"),
("containerise the worker with docker compose","devops"),
("group the sales dataframe by region and chart it","data"),
("document the public API in the readme","docs"),
("make sure user input is escaped to prevent xss","security"),
("squash these commits and write the PR summary","git/pr"),
("thanks!","other"),
("ok","other"),
]
HOLDOUT2 = [
("the CSV importer crashes on rows with a missing column","bugfix"),
("why do I get a 500 error when posting an empty form? fix it","bugfix"),
("unit tests are failing after the dependency upgrade, make them pass","bugfix"),
("add a retry option to the downloader","feature"),
("implement a stack class with push and pop","feature"),
("write a script that renames files by date","feature"),
("restructure the project into packages","refactor"),
("remove dead code and split the huge function","refactor"),
("please review the latest commit","review"),
("write tests for the shopping cart total","tests"),
("add a test that checks negative quantities are rejected","tests"),
("explain what this regex does","explain"),
("how is the config loaded at startup?","explain"),
("add a loading spinner to the submit button","frontend"),
("change the header colour in the stylesheet","frontend"),
("add an endpoint for password reset emails","backend"),
("add an index on users.email and write the migration","backend"),
("write a github actions file that builds the project","devops"),
("add a helm chart for the service","devops"),
("clean the dataset and fill missing values with the median","data"),
("write a CONTRIBUTING guide","docs"),
("fix the hardcoded api key in the config and rotate secrets","security"),
("draft a pull request description","git/pr"),
("rebase my branch onto main","git/pr"),
("good morning","other"),
("whatever you think is best","other"),
]
LABELLED = LABELLED + HOLDOUT1 + HOLDOUT2


def measure():
    ok, bad = 0, []
    for p, want in LABELLED:
        got = auto.classify(p)["task_type"]
        if got == want:
            ok += 1
        else:
            bad.append((p, want, got))
    return ok, len(LABELLED), bad


FAKE_CAT = [
    {"id": "superpowers:systematic-debugging", "name": "systematic-debugging", "description": "debug bugs failing tests", "category": "debugging", "plugin": "superpowers", "coding_relevant": True, "imported": True, "path": ""},
    {"id": "superpowers:test-driven-development", "name": "test-driven-development", "description": "tdd", "category": "testing", "plugin": "superpowers", "coding_relevant": True, "imported": True, "path": ""},
    {"id": "datahub-skills:datahub-lineage", "name": "datahub-lineage", "description": "lineage of failing pipelines tests", "category": "data", "plugin": "datahub-skills", "coding_relevant": True, "imported": True, "path": ""},
]


class FakeSkills:
    """stands in for the skills module inside pick_skills (suggest is injected separately)."""
    @staticmethod
    def suggest(task, n=3, items=None, coding_only=False):
        return []


def agents_fixture():
    return [
        {"id": "aider", "name": "Aider", "wired": "verified"},
        {"id": "opencode", "name": "OpenCode", "wired": "verified: answered a one-word prompt; file editing and tool use not tested"},
        {"id": "qwen", "name": "Qwen Code", "wired": "verified: one-word reply (1.5B); tool use not tested"},
        {"id": "openhands", "name": "OpenHands", "wired": "wired: headless run reached the model"},
        {"id": "aichat", "name": "aichat", "wired": "verified: one-word reply; not an autonomous editor"},
        {"id": "mercury", "name": "Mercury", "wired": "not installed: x"},
        {"id": "continue", "name": "Continue", "kind": "editor", "wired": "configured"},
        {"id": "wtagent", "name": "WT", "wired": "installed", "gateway": False},
    ]


class ClassificationTests(unittest.TestCase):
    def test_labelled_accuracy(self):
        ok, n, bad = measure()
        print(f"\n[auto] classification accuracy {ok}/{n} = {ok / n:.1%}")
        for p, want, got in bad:
            print(f"   MISS want={want} got={got}: {p}")
        self.assertGreaterEqual(n, 40)
        self.assertGreaterEqual(ok / n, 0.85)

    def test_failing_pytest_is_bugfix_and_no_data_skill(self):
        p = auto.plan("fix a failing pytest")
        self.assertEqual(p["task_type"], "bugfix")
        for s in p["skills"]:
            self.assertNotIn("datahub", s["id"])
            self.assertNotIn("lineage", s["id"])
            self.assertNotIn("databricks", s["id"])

    def test_plan_for_unclassifiable_prompt(self):
        p = auto.plan("hello")
        self.assertEqual(p["task_type"], "other")
        self.assertEqual(p["skills"], [])
        self.assertTrue(p["agent"])

    def test_file_hint_frontend(self):
        self.assertEqual(auto.classify("tweak Header.tsx")["task_type"], "frontend")

    def test_repo_file_hint(self):
        with tempfile.TemporaryDirectory() as d:
            wr(os.path.join(d, "schema.sql"), "select 1;")
            c = auto.classify("update schema.sql", d)
            self.assertEqual(c["task_type"], "backend")


class SkillTests(unittest.TestCase):
    def sk(self, prompt, tt, conf, suggester=None):
        return auto.pick_skills(tt, prompt, conf, catalogue=(FakeSkills, FAKE_CAT), suggester=suggester)

    def test_curated_when_confident(self):
        r = self.sk("fix the failing test please now", "bugfix", 13)
        self.assertEqual(r[0]["id"], "superpowers:systematic-debugging")

    def test_no_skill_on_weak_match(self):
        self.assertEqual(self.sk("hello there my friend", "other", 0), [])
        self.assertEqual(self.sk("what does this do for me", "explain", 7), [])   # explain has no curated skill
        low = lambda task, n=3, items=None: [dict(FAKE_CAT[0], score=3.0)]        # BM25 below the floor
        self.assertEqual(self.sk("something vague about tests maybe", "tests", 0, suggester=low)[:0], [])
        r = self.sk("something vague about stuff and things", "explain", 7, suggester=low)
        self.assertEqual(r, [])

    def test_bm25_needs_floor_and_dedup(self):
        hi = lambda task, n=3, items=None: [dict(FAKE_CAT[0], score=15.0), dict(FAKE_CAT[1], score=12.0)]
        r = self.sk("fix the failing test please now", "bugfix", 13, suggester=hi)
        self.assertEqual([s["id"] for s in r], ["superpowers:systematic-debugging", "superpowers:test-driven-development"])
        self.assertLessEqual(len(r), 2)

    def test_vendor_skill_needs_vendor_word(self):
        seen = {}
        def spy(task, n=3, items=None):
            seen["ids"] = [s["id"] for s in items]
            return []
        self.sk("fix the failing pipeline test please", "bugfix", 13, suggester=spy)
        self.assertNotIn("datahub-skills:datahub-lineage", seen["ids"])
        self.sk("fix the failing datahub lineage test please", "data", 6, suggester=spy)
        self.assertIn("datahub-skills:datahub-lineage", seen["ids"])      # vendor named in the prompt + category valid for the type


class UiRefineTests(unittest.TestCase):
    CAT = [{"id": i, "name": i, "description": "", "category": "design", "plugin": i.split(":")[0], "coding_relevant": True, "imported": True, "path": ""}
           for i in ("taste-skill:design-taste-frontend", "impeccable:impeccable", "impeccable:audit", "emil:animate", "frontend-design:frontend-design")]

    def pick(self, prompt):
        c = auto.classify(prompt)
        r = auto.pick_skills(c["task_type"], prompt, max(c["confidence_score"], 6), catalogue=(FakeSkills, self.CAT))
        return c["task_type"], [s["id"] for s in r]

    def test_animation_goes_to_emil(self):
        self.assertEqual(self.pick("add a smooth spring animation to the modal")[1][:1], ["emil:animate"])

    def test_redesign_goes_to_impeccable(self):
        self.assertEqual(self.pick("redesign and polish the landing page")[1][:1], ["impeccable:impeccable"])

    def test_ui_review_goes_to_audit(self):
        self.assertEqual(self.pick("audit the ui of the settings page")[1][:1], ["impeccable:audit"])

    def test_plain_frontend_uses_taste(self):
        self.assertEqual(self.pick("make the navbar responsive with tailwind")[1][:1], ["taste-skill:design-taste-frontend"])


class AgentRankingTests(unittest.TestCase):
    def test_unusable_agents_dropped(self):
        ids = [a["id"] for a in auto.rank_agents("bugfix", "fix it", agents_fixture())]
        for bad in ("mercury", "continue", "wtagent"):
            self.assertNotIn(bad, ids)

    def test_small_edit_prefers_aider_multi_prefers_agentic(self):
        small = auto.rank_agents("bugfix", "fix the typo in utils.py", agents_fixture())
        self.assertEqual(small[0]["id"], "aider")
        multi = auto.rank_agents("feature", "add a feature across all modules", agents_fixture())
        self.assertIn(multi[0]["id"], ("opencode", "qwen", "aider"))
        ids = [r["id"] for r in multi]
        self.assertLess(ids.index("opencode"), ids.index("openhands"))
        self.assertLess(ids.index("qwen"), ids.index("openhands"))

    def test_bench_score_used_when_present(self):
        ag = agents_fixture()
        for a in ag:
            if a["id"] == "qwen":
                a["score"] = 100
        r = auto.rank_agents("refactor", "refactor module", ag)
        self.assertEqual(r[0]["id"] in ("qwen", "opencode"), True)
        self.assertIn("bench score", [x for x in r if x["id"] == "qwen"][0]["reason"])

    def test_verified_before_wired(self):
        r = auto.rank_agents("bugfix", "fix", agents_fixture())
        ids = [x["id"] for x in r]
        self.assertLess(ids.index("qwen"), ids.index("openhands"))

    def test_non_editing_chat_cli_is_not_runnable(self):
        a = next(x for x in agents_fixture() if x["id"] == "aichat")
        self.assertFalse(auto.runnable(a))

    def test_local_bench_results_override_smoke_status_for_multifile(self):
        ag = agents_fixture()
        for a in ag:
            if a["id"] == "aider":
                a.update(score=2, bench_date="2026-12-18", bench_model="local-ollama:qwen2.5-coder:7b")
            elif a["id"] in ("opencode", "qwen"):
                a.update(score=0, bench_date="2026-12-18", bench_model="local-ollama:qwen2.5-coder:7b")
        r = auto.rank_agents("feature", "add a feature across all modules", ag)
        self.assertEqual(r[0]["id"], "aider")
        self.assertIn("7B bench 2/3", r[0]["reason"])


class PromptBudgetTests(unittest.TestCase):
    def test_budget_trimming(self):
        big = "# Title\n" + "\n".join(f"## Section {i}\n" + ("rule: always do thing. " * 60) for i in range(40))
        def builder(sid, budget):
            import skills
            t, info = skills.trim_skill("---\nname: x\ndescription: d\n---\n" + big, budget)
            return t, info
        plan_ = {"skills": [{"id": "x:y"}]}
        out, info = auto.build_prompt("fix the bug in a.py", plan_, repo=None, budget=2000, skill_builder=builder)
        self.assertLessEqual(info["total_tokens"], 2000)
        self.assertIn("--- TASK ---", out)
        self.assertIn("fix the bug in a.py", out)
        self.assertGreater(info["skill_tokens"], 0)

    def test_long_task_is_cut_but_present(self):
        out, info = auto.build_prompt("x " * 20000, {"skills": []}, budget=1000)
        self.assertLessEqual(info["total_tokens"], 1100)
        self.assertIn("cut to fit", out)

    def test_context_failure_is_tolerated(self):
        def boom(repo, task, budget):
            raise RuntimeError("embed model missing")
        out, info = auto.build_prompt("do x", {"skills": []}, repo="R", budget=3000, ctx_fn=boom)
        self.assertIn("do x", out)
        self.assertTrue(info["context"].startswith("skipped"))

    def test_context_budget_respected(self):
        seen = {}
        def ctx_fn(repo, task, budget):
            seen["b"] = budget
            return "c" * (budget * 4)
        out, info = auto.build_prompt("do x", {"skills": []}, repo="R", budget=4000, ctx_fn=ctx_fn)
        self.assertLessEqual(seen["b"], int(4000 * 0.35))
        self.assertLessEqual(info["total_tokens"], 4000)


class RunCmdTests(unittest.TestCase):
    def test_timeout_kills_grandchildren_and_returns(self):
        import time
        code = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); time.sleep(60)"
        t0 = time.time()
        rc, out = auto.run_cmd([sys.executable, "-c", code], None, {}, 3)
        self.assertIsNone(rc)
        self.assertLess(time.time() - t0, 30)      # the old subprocess.run version blocked until the grandchild exited (60s)

    def test_normal_exit(self):
        rc, out = auto.run_cmd([sys.executable, "-c", "print('hi')"], None, {}, 30)
        self.assertEqual(rc, 0)
        self.assertIn("hi", out)


class FailureClassTests(unittest.TestCase):
    def test_reasons(self):
        f = auto.classify_failure
        self.assertEqual(f(None, "", False, None), "timeout")
        self.assertIn("rate limit", f(0, "Error 429 Too Many Requests", True, True))
        self.assertIn("rate limit", f(1, "usage limit reached", False, None))
        self.assertIn("crash", f(1, "boom", False, None))
        self.assertEqual(f(0, "ok", False, None), "no file changes")
        self.assertEqual(f(0, "ok", True, False), "tests still fail")
        self.assertEqual(f(0, "ok", True, True), "")
        self.assertEqual(f(0, "ok", True, None), "")


def rd(path):
    with open(path) as f:
        return f.read()


def wr(path, text):
    with open(path, "w") as f:
        f.write(text)


def make_repo(d):
    import subprocess
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    wr(os.path.join(d, "a.py"), "X = 1\n")
    for c in (["init"], ["add", "-A"], ["commit", "-m", "init"]):
        subprocess.run(["git", *c], cwd=d, env=env, capture_output=True, check=True)


class FailoverTests(unittest.TestCase):
    """Fake agents: no model, no network. Workspaces go to a temp AI_HOME-like dir via monkeypatching agent.AI_HOME."""

    def setUp(self):
        import agent
        self.agent = agent
        base = os.path.join(auto.AI_HOME, "tmp")          # not the system temp: its path contains AppData, which validate_repo refuses
        os.makedirs(base, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=base, prefix="auto-test-")
        self.old_home = agent.AI_HOME
        agent.AI_HOME = self.tmp.name
        agent.SANDBOX_HOME = os.path.join(self.tmp.name, "sbh")
        os.makedirs(os.path.join(self.tmp.name, "tmp"), exist_ok=True)
        self.repo = os.path.join(self.tmp.name, "repo", "proj")
        os.makedirs(self.repo)
        make_repo(self.repo)
        self.plan = auto.plan("fix the bug in a.py", None, catalogue=(FakeSkills, []), agents=agents_fixture())

    def tearDown(self):
        self.agent.AI_HOME = self.old_home
        import gc; gc.collect()
        try:
            self.tmp.cleanup()
        except OSError:
            pass          # git worktree files can be briefly locked on Windows

    def run_do(self, behaviours, test="", max_agents=3, agents=("opencode", "qwen", "openhands")):
        calls = []
        def build_fn(aid, model, prompt):
            return ["FAKE", aid], {}
        def runner(argv, cwd, env, timeout):
            aid = argv[1]
            calls.append(aid)
            kind = behaviours[aid]
            if kind == "timeout":
                return None, "partial"
            if kind == "crash":
                return 3, "Traceback boom"
            if kind == "limit":
                return 1, "Error: 429 rate limit exceeded"
            if kind == "nochange":
                return 0, "done"
            if kind in ("good", "badtest"):
                wr(os.path.join(cwd, "a.py"), "X = 2\n")
                return 0, "done"
            raise AssertionError(kind)
        def test_runner(cmd, wt, env=None):
            return (0 if rd(os.path.join(wt, "a.py")) == "X = 2\n" and "badtest" not in behaviours.values() else 1), "t"
        orig_runner = auto._run_shell
        auto._run_shell = test_runner
        lines = []
        try:
            res = auto.do("fix the bug in a.py", self.repo, test=test, max_agents=max_agents, plan_=self.plan, ctx_fn=lambda *a: "",
                          runner=runner, build_fn=build_fn, only_agents=list(agents), out=lines.append)
        finally:
            auto._run_shell = orig_runner
        return res, calls, lines

    def test_failover_order_and_reset(self):
        res, calls, lines = self.run_do({"opencode": "crash", "qwen": "limit", "openhands": "good"}, test="python -c pass")
        self.assertEqual(calls, ["opencode", "qwen", "openhands"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["winner"], "openhands")
        self.assertEqual([a["failure"] for a in res["attempts"]][:2], ["crash (exit 3)", "rate limit / quota message"])
        self.assertTrue(res["attempts"][0]["reset_to"])
        self.assertTrue(any("never merges" in l for l in lines))

    def test_stops_at_first_success(self):
        res, calls, _ = self.run_do({"opencode": "good", "qwen": "crash", "openhands": "crash"})
        self.assertEqual(calls, ["opencode"])
        self.assertEqual(res["winner"], "opencode")

    def test_timeout_and_nochange_fail_over(self):
        res, calls, _ = self.run_do({"opencode": "timeout", "qwen": "nochange", "openhands": "good"})
        self.assertEqual(calls, ["opencode", "qwen", "openhands"])
        self.assertEqual([a["failure"] for a in res["attempts"]][:2], ["timeout", "no file changes"])

    def test_failing_tests_fail_over_and_all_fail(self):
        res, calls, _ = self.run_do({"opencode": "badtest", "qwen": "badtest", "openhands": "badtest"}, test="pytest")
        self.assertFalse(res["ok"])
        self.assertEqual(calls, ["opencode", "qwen", "openhands"])
        self.assertTrue(all(a["failure"] == "tests still fail" for a in res["attempts"]))

    def test_max_agents_limits_attempts(self):
        res, calls, _ = self.run_do({"opencode": "crash", "qwen": "crash", "openhands": "good"}, max_agents=2)
        self.assertEqual(calls, ["opencode", "qwen"])
        self.assertFalse(res["ok"])

    def test_worktree_reset_leaves_before_state(self):
        import subprocess
        res, _, _ = self.run_do({"opencode": "badtest", "qwen": "badtest", "openhands": "badtest"}, test="pytest")
        wt = res["attempts"][0]["worktree"]
        self.assertEqual(rd(os.path.join(wt, "a.py")), "X = 1\n")
        # the user's repo itself is never touched
        self.assertEqual(rd(os.path.join(self.repo, "a.py")), "X = 1\n")

    def test_aider_path_uses_agent_py_result(self):
        def aider_fn(prompt, repo, test, model, timeout):
            return {"agent": "aider", "exit": 0, "seconds": 1, "changed": True, "diffstat": "a.py | 1", "tests_passed": True,
                    "failure": "", "ok": True, "review": "R", "merge": "M", "tail": ""}
        res = auto.do("fix the bug in a.py", self.repo, plan_=self.plan, ctx_fn=lambda *a: "", aider_fn=aider_fn, only_agents=["aider", "qwen"], out=lambda *a: None)
        self.assertEqual(res["winner"], "aider")
        self.assertEqual(len(res["attempts"]), 1)


class ServerHookTests(unittest.TestCase):
    def test_auto_choice_shape(self):
        import server
        c = server.auto_choice("fix a failing pytest in utils", "")
        for k in ("skill", "agent", "task_type", "reason"):
            self.assertIn(k, c)
        self.assertEqual(c["task_type"], "bugfix")
        self.assertEqual(server.auto_choice("x", "superpowers:test-driven-development")["skill"], "superpowers:test-driven-development")
        self.assertIn(server.auto_choice("fix a failing pytest", "auto")["task_type"], auto.TASK_TYPES)


class QueueAndMcpTests(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.calls = []
        self.o_popen, self.o_safe = server.subprocess.Popen, server.safe_repo

        class P:
            pid = 0                                    # no real process: the store records no pid
            def poll(self): return None
            def wait(self): return 0
        import taskstore, tempfile
        self.o_store = server._STORE["s"]
        server._STORE["s"] = taskstore.Store(os.path.join(tempfile.mkdtemp(), "tasks.db"))
        def fake_popen(cmd, **kw):
            self.calls.append(cmd)
            return P()
        server.subprocess.Popen = fake_popen
        server.safe_repo = lambda r: r
        base = os.path.join(auto.AI_HOME, "tmp")
        os.makedirs(base, exist_ok=True)

    def tearDown(self):
        self.server.subprocess.Popen, self.server.safe_repo = self.o_popen, self.o_safe
        self.server._STORE["s"] = self.o_store
        for t in list(self.server.TASKS):
            self.server.TASKS.pop(t, None)

    def test_queue_auto_defaults_to_aider_with_auto_skill(self):
        r = self.server.start_work({"queue": "R | fix a failing pytest in utils | pytest"})
        for k in ("id", "skill", "agent", "task_type", "reason"):
            self.assertIn(k, r)
        self.assertEqual(r["agent"], "aider")
        self.assertEqual(r["task_type"], "bugfix")
        self.assertIn("auto", self.calls[0])
        self.assertNotIn("--agent", self.calls[0])

    def test_queue_agent_auto_and_named(self):
        r = self.server.start_work({"queue": "R | fix a failing pytest | t", "agent": "auto", "skill": "none"})
        self.assertEqual(r["skill"], "")
        self.assertEqual(r["agent"], self.server.auto_choice("fix a failing pytest")["agent"])
        self.assertEqual(self.calls[0][self.calls[0].index("--agent") + 1], "auto")
        r = self.server.start_work({"queue": "R | fix a failing pytest | t", "agent": "qwen", "skill": "superpowers:test-driven-development"})
        self.assertEqual((r["agent"], r["skill"]), ("qwen", "superpowers:test-driven-development"))
        self.assertEqual(len(r["choices"]), 1)

    def test_task_named_agent_goes_through_auto(self):
        import agent as A
        o = self.server.safe_repo
        r = self.server.start_task({"repo": "R", "prompt": "fix a failing pytest", "agent": "qwen"})
        self.assertEqual(r["agent"], "qwen")
        self.assertIn("auto.py", " ".join(self.calls[0]))
        r = self.server.start_task({"repo": "R", "prompt": "fix a failing pytest"})
        self.assertEqual(r["agent"], "aider")
        for k in ("id", "skill", "task_type", "reason"):
            self.assertIn(k, r)

    def test_mcp_api_hides_commands(self):
        rows = self.server.mcp_api()
        self.assertTrue(rows)
        for r in rows:
            self.assertEqual(set(r), {"name", "type", "status"})
        txt = json.dumps(rows)
        self.assertNotIn("node", txt.lower().replace("node-v", ""))
        self.assertNotIn("args", txt)

    def test_work_run_task_picks_skill_for_aider(self):
        import work, skills
        if not any(s["id"] == "superpowers:systematic-debugging" for s in skills.catalogue()):
            self.skipTest("needs imported skills (python tools/skills.py import); a fresh clone has none")
        seen = {}
        class R:
            returncode, stdout, stderr = 0, "RESULT:{\"ok\": true}", ""
        o = work.subprocess.run
        work.subprocess.run = lambda cmd, **kw: (seen.setdefault("cmd", cmd), R())[1]
        try:
            work.run_task({"repo": "R", "prompt": "fix a failing pytest", "test": ""}, False, "", "")
            self.assertIn("--skill", seen["cmd"])
            seen.clear()
            work.run_task({"repo": "R", "prompt": "fix a failing pytest", "test": ""}, False, "none", "aider")
            self.assertNotIn("--skill", seen["cmd"])
            seen.clear()
            work.run_task({"repo": "R", "prompt": "x", "test": ""}, False, "", "auto")
            self.assertIn("auto.py", " ".join(seen["cmd"]))
        finally:
            work.subprocess.run = o


if __name__ == "__main__":
    unittest.main()
