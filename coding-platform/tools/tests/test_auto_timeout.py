"""auto.run_cmd must return soon after its timeout even when the agent left a process holding its output open."""
import os, sys, time, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import auto  # noqa: E402

CHILD = ("import subprocess, sys, time; "
         "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
         "creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0)); "
         "print('started', flush=True); time.sleep(60)")


class Timeout(unittest.TestCase):
    def test_returns_after_timeout_with_detached_grandchild(self):
        t0 = time.time()
        rc, out = auto.run_cmd([sys.executable, "-c", CHILD], os.getcwd(), {}, 3)
        took = time.time() - t0
        self.assertIsNone(rc)
        self.assertIn("started", out)
        self.assertLess(took, 40, f"run_cmd blocked for {took:.0f}s")

    def test_normal_exit_keeps_output(self):
        rc, out = auto.run_cmd([sys.executable, "-c", "print('hello')"], os.getcwd(), {}, 30)
        self.assertEqual(rc, 0)
        self.assertIn("hello", out)


if __name__ == "__main__":
    unittest.main()
