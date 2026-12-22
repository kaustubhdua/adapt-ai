"""A timeout on the local model (busy CPU) must not take it out of rotation; cloud providers still cool down."""
import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gateway as G  # noqa: E402
import tempfile as _tf  # noqa: E402
G.LOG = __import__('os').path.join(_tf.mkdtemp(), 'gateway.log')   # keep test traffic out of the real log

CFG = {"providers": [
    {"name": "cloudy", "base_url": "https://example.invalid/v1", "key_env": "CLOUDY_KEY", "trains_on_prompts": False},
    {"name": "local-ollama", "base_url": "http://127.0.0.1:11434/v1", "local": True},
]}


class LocalBusy(unittest.TestCase):
    def pool(self):
        return G.Pool(CFG, env={"CLOUDY_KEY": "k"}, now=lambda: 1000.0, state_path=os.path.join(tempfile.mkdtemp(), "s.json"))

    def test_local_timeout_keeps_it_usable(self):
        pl = self.pool()
        local = next(p for p in pl.providers() if p["name"] == "local-ollama")
        for _ in range(4):
            reason = pl.fail(local, 0)
        self.assertIn("busy", reason)
        self.assertLessEqual(pl.ready_at(local, 1000.0), 1000.0)   # <= now means usable now

    def test_cloud_timeout_still_cools(self):
        pl = self.pool()
        cloud = next(p for p in pl.providers() if p["name"] == "cloudy")
        pl.fail(cloud, 0)
        self.assertGreater(pl.ready_at(cloud, 1000.0), 1000.0)


if __name__ == "__main__":
    unittest.main()
