"""Persistent task store: state machine rules, retry and budget limits, checkpoints, and survival across restarts."""
import os, sys, tempfile, time, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import taskstore as T  # noqa: E402


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "tasks.db")
        self.s = T.Store(self.path)

    def test_migrated_once(self):
        self.assertEqual(self.s.version(), len(T.MIGRATIONS))
        self.assertEqual(T.Store(self.path).version(), len(T.MIGRATIONS))   # re-opening does not re-run migrations

    def test_happy_path_and_history(self):
        t = self.s.create("auto", "add a feature", repo="R")
        for st in ("PLANNING", "ASSIGNED", "EXECUTING", "TESTING", "REVIEWING", "COMPLETED"):
            self.s.transition(t, st, f"to {st}")
        got = self.s.get(t)
        self.assertEqual(got["state"], "COMPLETED")
        self.assertEqual([e["state"] for e in got["events"]], ["QUEUED", "PLANNING", "ASSIGNED", "EXECUTING", "TESTING", "REVIEWING", "COMPLETED"])

    def test_illegal_and_final_transitions(self):
        t = self.s.create("auto", "x")
        with self.assertRaises(T.TransitionError):
            self.s.transition(t, "COMPLETED")          # QUEUED cannot jump to COMPLETED
        self.s.cancel(t)
        with self.assertRaises(T.TransitionError):
            self.s.transition(t, "EXECUTING")          # final states are final

    def test_retry_limit_stops_loops(self):
        t = self.s.create("auto", "x", max_attempts=2)
        self.s.transition(t, "EXECUTING"); self.s.transition(t, "DEBUGGING")
        self.s.transition(t, "EXECUTING"); self.s.transition(t, "DEBUGGING")
        self.assertEqual(self.s.transition(t, "EXECUTING"), "FAILED")
        self.assertIn("retry limit", self.s.get(t)["events"][-1]["message"])

    def test_budget_deadline(self):
        t = self.s.create("auto", "x", budget_seconds=0.01)
        time.sleep(0.05)
        self.assertEqual(self.s.transition(t, "EXECUTING"), "FAILED")

    def test_survives_restart_and_recovers(self):
        a = self.s.create("auto", "keep going", max_attempts=3)
        self.s.transition(a, "EXECUTING", pid=999999)
        b = self.s.create("auto", "out of tries", max_attempts=1)
        self.s.transition(b, "EXECUTING", pid=999998)
        self.s.checkpoint(a, "before", commit_sha="abc123")
        s2 = T.Store(self.path)                         # a new process opening the same file
        changed = dict(s2.recover(alive=lambda pid: False))
        self.assertEqual(changed, {a: "QUEUED", b: "FAILED"})
        self.assertEqual(s2.get(a)["checkpoints"][0]["commit_sha"], "abc123")
        self.assertIn("interrupted", s2.get(a)["events"][-1]["message"])

    def test_running_process_is_left_alone(self):
        a = self.s.create("auto", "x")
        self.s.transition(a, "EXECUTING", pid=os.getpid())
        self.assertEqual(self.s.recover(alive=T.pid_alive), [])

    def test_result_round_trip_and_validation(self):
        with self.assertRaises(ValueError):
            self.s.create("auto", "  ")
        t = self.s.create("auto", "x")
        self.s.transition(t, "EXECUTING")
        self.s.transition(t, "FAILED", "agent timed out", result={"ok": False, "attempts": [1, 2]})
        self.assertEqual(self.s.get(t)["result"], {"ok": False, "attempts": [1, 2]})
        self.assertEqual([x["id"] for x in self.s.list(states=["FAILED"])], [t])


if __name__ == "__main__":
    unittest.main()
