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
