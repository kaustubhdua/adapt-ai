"""The gptme fsync shim: only EBADF on Windows is ignored; other errors still raise; the launcher passes it."""
import errno, importlib.util, os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
SHIM = os.path.join(os.path.dirname(__file__), "..", "shims", "gptme", "sitecustomize.py")


@unittest.skipUnless(os.name == "nt", "the shim only acts on Windows")
class Shim(unittest.TestCase):
    def setUp(self):
        self.real = os.fsync

    def tearDown(self):
        os.fsync = self.real

    def load(self, behaviour):
        os.fsync = behaviour
        spec = importlib.util.spec_from_file_location("kd_gptme_shim", SHIM)
        spec.loader.exec_module(importlib.util.module_from_spec(spec))

    def test_ebadf_ignored(self):
        def bad(fd):
            raise OSError(errno.EBADF, "Bad file descriptor")
        self.load(bad)
        self.assertIsNone(os.fsync(3))

    def test_other_errors_raise(self):
        def full(fd):
            raise OSError(errno.ENOSPC, "No space left")
        self.load(full)
        with self.assertRaises(OSError):
            os.fsync(3)

    def test_launcher_sets_pythonpath(self):
        import agents as A
        saved = A.gw_key
        A.gw_key = lambda: "test-key"        # a fresh data folder (CI) has no gateway key file yet
        try:
            _, env = A.build("gptme", "m", "hi")
        finally:
            A.gw_key = saved
        self.assertTrue(env["PYTHONPATH"].endswith(os.path.join("shims", "gptme")))


if __name__ == "__main__":
    unittest.main()
