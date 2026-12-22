"""Tasks started by the engine are persisted: result recorded when the agent ends, cancel kills it, history survives."""
import json, os, sys, tempfile, time, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import server as S  # noqa: E402
import taskstore  # noqa: E402

OK_AGENT = "import json; print('working'); print('RESULT:' + json.dumps({'ok': True, 'branch': 'ai/x'}))"
BAD_AGENT = "import json, sys; print('RESULT:' + json.dumps({'ok': False, 'failure': 'tests failed'})); sys.exit(1)"
SLOW_AGENT = "import time; time.sleep(60)"


class EngineTasks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        S._STORE["s"] = taskstore.Store(os.path.join(self.tmp, "tasks.db"))

    def tearDown(self):
        S._STORE["s"] = None

    def run_fake(self, code, wait=True):
        tid = S.store().create("aider", "fake task", repo=self.tmp)
        log = os.path.join(self.tmp, tid + ".log")
        S._launch(tid, [sys.executable, "-c", code], log, {"repo": self.tmp, "prompt": "fake task", "agent": "aider", "skill": ""})
        if wait:
            for _ in range(100):
                if S.store().get(tid, events=False)["state"] in taskstore.FINAL:
                    break
                time.sleep(0.1)
        return tid

    def test_success_is_recorded_with_result(self):
        tid = self.run_fake(OK_AGENT)
        t = S.store().get(tid)
        self.assertEqual(t["state"], "COMPLETED")
        self.assertEqual(t["branch"], "ai/x")
        self.assertEqual([e["state"] for e in t["events"]], ["QUEUED", "EXECUTING", "COMPLETED"])

    def test_failure_is_recorded_with_reason(self):
        t = S.store().get(self.run_fake(BAD_AGENT))
        self.assertEqual((t["state"], t["error"]), ("FAILED", "tests failed"))

    def test_cancel_kills_and_stays_cancelled(self):
        tid = self.run_fake(SLOW_AGENT, wait=False)
        pid = S.store().get(tid, events=False)["pid"]
        self.assertTrue(taskstore.pid_alive(pid))
        self.assertEqual(S.cancel_task(tid)["state"], "CANCELLED")
        time.sleep(1.5)
        self.assertFalse(taskstore.pid_alive(pid))
        self.assertEqual(S.store().get(tid, events=False)["state"], "CANCELLED")

    def test_view_and_list_after_restart(self):
        tid = self.run_fake(OK_AGENT)
        S.TASKS.pop(tid, None)                          # as after a restart: nothing in memory
        v = S.task_view(tid)
        self.assertEqual((v["state"], v["running"], v["result"]["ok"]), ("COMPLETED", False, True))
        self.assertIn(tid, [r["id"] for r in S.tasks_api()])

    def test_only_queued_tasks_resume(self):
        tid = self.run_fake(OK_AGENT)
        with self.assertRaises(ValueError):
            S.resume_task(tid)


if __name__ == "__main__":
    unittest.main()


class Reattach(unittest.TestCase):
    def test_running_agent_is_watched_after_a_restart(self):
        tmp = tempfile.mkdtemp()
        S._STORE["s"] = taskstore.Store(os.path.join(tmp, "tasks.db"))
        try:
            import subprocess
            log = os.path.join(tmp, "x.log")
            code = "import json, time; time.sleep(2); print('RESULT:' + json.dumps({'ok': True}))"
            with open(log, "w") as f:
                p = subprocess.Popen([sys.executable, "-c", code], stdout=f, stderr=subprocess.STDOUT)
            tid = S.store().create("auto", "survives restart", repo=tmp)
            S.store().transition(tid, "EXECUTING", pid=p.pid, log=log)
            S.TASKS.pop(tid, None)                       # the old server's memory is gone
            self.assertEqual(S.reattach(), 1)
            for _ in range(60):
                if S.store().get(tid, events=False)["state"] == "COMPLETED":
                    break
                time.sleep(0.25)
            self.assertEqual(S.store().get(tid, events=False)["state"], "COMPLETED")
        finally:
            S._STORE["s"] = None


class Stream(unittest.TestCase):
    def test_stream_sends_states_and_log_until_done(self):
        import http.client, json as J, threading
        from http.server import ThreadingHTTPServer
        tmp = tempfile.mkdtemp()
        S._STORE["s"] = taskstore.Store(os.path.join(tmp, "tasks.db"))
        old_port = S.PORT
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        S.PORT = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            tid = S.store().create("aider", "streamed", repo=tmp)
            log = os.path.join(tmp, tid + ".log")
            code = "import json, time\nfor i in range(3):\n    print('step', i, flush=True); time.sleep(0.4)\nprint('RESULT:' + json.dumps({'ok': True}))"
            S._launch(tid, [sys.executable, "-c", code], log, {"repo": tmp, "prompt": "streamed", "agent": "aider", "skill": ""})
            c = http.client.HTTPConnection("127.0.0.1", S.PORT, timeout=30)
            c.request("GET", f"/api/task/{tid}/stream", headers={"Host": f"127.0.0.1:{S.PORT}", "X-AI-Token": S.TOKEN})
            r = c.getresponse()
            events = [J.loads(l) for l in r.read().decode().splitlines() if l.strip()]
            c.close()
        finally:
            srv.shutdown(); srv.server_close(); S.PORT = old_port; S._STORE["s"] = None
        states = [e["state"] for e in events if "state" in e and "done" not in e]
        text = "".join(e.get("log", "") for e in events)
        self.assertEqual(states[0], "EXECUTING")
        self.assertEqual(states[-1], "COMPLETED")
        self.assertIn("step 2", text)
        self.assertTrue(events[-1].get("done"))


class PullRequest(unittest.TestCase):
    """open_pr: refuses unfinished tasks; pushes the task branch and opens a PR via github_int (isolated here)."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        S._STORE["s"] = taskstore.Store(os.path.join(self.tmp, "tasks.db"))
        import github_int
        self.gh = github_int
        self.calls = []
        self.saved = (github_int.push, github_int.create_pr, S.safe_repo)
        github_int.push = lambda repo, branch: self.calls.append(("push", branch)) or {"pushed": branch}
        github_int.create_pr = lambda repo, branch, title, body, base=None, draft=False: (
            self.calls.append(("pr", branch, title, draft)) or {"number": 3, "url": "https://github.com/me/p/pull/3", "draft": draft})
        S.safe_repo = lambda r: r

    def tearDown(self):
        self.gh.push, self.gh.create_pr, S.safe_repo = self.saved
        S._STORE["s"] = None

    def done_task(self, state="COMPLETED"):
        tid = S.store().create("aider", "Fix the add bug\nmore detail", repo=self.tmp)
        S.store().transition(tid, "EXECUTING")
        S.store().transition(tid, state, result={"ok": True, "tests_passed": True, "branch": "ai/fix-1"}, branch="ai/fix-1")
        return tid

    def test_pr_for_completed_task(self):
        tid = self.done_task()
        pr = S.open_pr(tid, {})
        self.assertEqual(pr["number"], 3)
        self.assertEqual(self.calls, [("push", "ai/fix-1"), ("pr", "ai/fix-1", "Fix the add bug", True)])   # draft by default
        self.assertEqual(S.store().get(tid)["events"][-1]["message"], "pull request opened")

    def test_refuses_unfinished_or_failed(self):
        with self.assertRaises(ValueError):
            S.open_pr(self.done_task("FAILED"), {})
        self.assertEqual(self.calls, [])

    def test_missing_token_becomes_a_clear_error(self):
        def no_token(*a, **k):
            raise PermissionError("set GITHUB_TOKEN")
        self.gh.create_pr = no_token
        with self.assertRaises(ValueError) as e:
            S.open_pr(self.done_task(), {})
        self.assertIn("GITHUB_TOKEN", str(e.exception))



class TaskCi(PullRequest):
    """task_ci: reads GitHub Actions runs for the task's branch; never needs a token for reads."""
    def test_ci_state_from_latest_run(self):
        tid = self.done_task()
        saved = (self.gh.owner_repo, self.gh.checks)
        self.gh.owner_repo = lambda repo: ("me", "p")
        try:
            self.gh.checks = lambda repo, ref: [{"name": "ci", "sha": "abc1234", "status": "completed", "conclusion": "failure", "url": "u"}]
            r = S.task_ci(tid)
            self.assertEqual((r["available"], r["branch"], r["state"]), (True, "ai/fix-1", "failed"))
            self.gh.checks = lambda repo, ref: [{"name": "ci", "sha": "abc1234", "status": "in_progress", "conclusion": None, "url": "u"}]
            self.assertEqual(S.task_ci(tid)["state"], "running")
            self.gh.checks = lambda repo, ref: []
            self.assertEqual(S.task_ci(tid)["state"], "none")
        finally:
            self.gh.owner_repo, self.gh.checks = saved

    def test_not_a_github_repo(self):
        tid = self.done_task()
        r = S.task_ci(tid)    # the temp folder is not a git repo with a GitHub remote
        self.assertFalse(r["available"])
