"""run_cmd mirrors agent output while it runs, keeps the tail, and still enforces the timeout."""
import os, sys, time, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import auto  # noqa: E402

PY = sys.executable


class Live(unittest.TestCase):
    def test_output_arrives_before_exit(self):
        seen = []
        script = "import time,sys\nprint('first', flush=True)\ntime.sleep(5)\nprint('\\x1b[32msecond\\x1b[0m', flush=True)"
        t0 = time.time()
        rc, out = auto.run_cmd([PY, "-c", script], ".", {}, 60, live=lambda s: seen.append((time.time() - t0, s)))
        self.assertEqual(rc, 0)
        first = [t for t, s in seen if "first" in s]
        self.assertTrue(first and first[0] < 4.5, seen)          # streamed while the process slept
        joined = "".join(s for _, s in seen)
        self.assertIn("second", joined)
        self.assertNotIn("\x1b[", joined)                        # colour codes stripped
        self.assertIn("first", out); self.assertIn("second", out)

    def test_timeout_still_kills(self):
        t0 = time.time()
        rc, _ = auto.run_cmd([PY, "-c", "import time; time.sleep(60)"], ".", {}, 3, live=lambda s: None)
        self.assertIsNone(rc)
        self.assertLess(time.time() - t0, 30)

    def test_without_live_unchanged(self):
        rc, out = auto.run_cmd([PY, "-c", "print('hi')"], ".", {}, 30)
        self.assertEqual((rc, out.strip()), (0, "hi"))


if __name__ == "__main__":
    unittest.main()
