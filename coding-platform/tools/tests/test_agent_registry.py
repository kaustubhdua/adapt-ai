"""Agent registry levels come from evidence only: a package on disk is never 'operational', a launch is never 'tested'."""
import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import agent_registry as R  # noqa: E402


class Levels(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.exe = os.path.join(self.tmp, "agent.exe"); open(self.exe, "w").close()
        self.saved = (R._build, R.gateway_up, R.SMOKE, R.BENCH, R.capabilities)
        R.SMOKE = os.path.join(self.tmp, "smoke.json")
        R.BENCH = [os.path.join(self.tmp, "bench.json")]
        R.capabilities = lambda: {}
        R._build = lambda aid: ([self.exe, "run"], "") if aid != "gone" else ([os.path.join(self.tmp, "missing.exe")], "")
        R.gateway_up = lambda timeout=3: True

    def tearDown(self):
        R._build, R.gateway_up, R.SMOKE, R.BENCH, R.capabilities = self.saved

    def level(self, aid="a"):
        return next(r for r in R.status()["agents"] if r["id"] == aid)

    def write(self, path, obj):
        json.dump(obj, open(path, "w"))

    def test_installed_and_gateway_is_only_connected(self):
        self.assertEqual(self.level("opencode")["level"], "connected")

    def test_missing_executable_is_available_only(self):
        R._build = lambda aid: ([os.path.join(self.tmp, "missing.exe")], "")
        r = self.level("opencode")
        self.assertEqual(r["level"], "available")
        self.assertTrue(any("missing" in w for w in r["why_not_higher"]))

    def test_gateway_down_stops_at_configured(self):
        R.gateway_up = lambda timeout=3: False
        self.assertEqual(self.level("opencode")["level"], "configured")

    def test_failed_smoke_is_not_operational(self):
        self.write(R.SMOKE, {"opencode": {"ok": False, "date": "2026-12-21", "model": "m", "seconds": 3}})
        self.assertEqual(self.level("opencode")["level"], "connected")

    def test_smoke_makes_operational_and_bench_pass_makes_tested(self):
        self.write(R.SMOKE, {"opencode": {"ok": True, "date": "2026-12-21", "model": "m", "seconds": 3}})
        self.assertEqual(self.level("opencode")["level"], "operational")
        self.write(R.BENCH[0], {"opencode|m|1": {"agent": "opencode", "task": "1", "model": "m", "pass": False, "date": "2026-12-21"}})
        self.assertEqual(self.level("opencode")["level"], "operational")      # a failed coding task is not 'tested'
        self.write(R.BENCH[0], {"opencode|m|1": {"agent": "opencode", "task": "1", "model": "m", "pass": True, "date": "2026-12-21"}})
        r = self.level("opencode")
        self.assertEqual((r["level"], r["integration"]), ("tested", "fully integrated"))

    def test_bench_pass_without_smoke_is_not_tested(self):
        self.write(R.BENCH[0], {"opencode|m|1": {"agent": "opencode", "task": "1", "model": "m", "pass": True, "date": "2026-12-21"}})
        self.assertEqual(self.level("opencode")["level"], "connected")

    def test_skipped_agents_are_unsupported(self):
        rows = R.status()["agents"]
        self.assertTrue(any(r["level"] == "unsupported" for r in rows))


if __name__ == "__main__":
    unittest.main()
