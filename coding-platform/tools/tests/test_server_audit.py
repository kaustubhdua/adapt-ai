"""Audit log: mutating calls and refused requests are recorded with who and the result; tokens and bodies never are."""
import http.client, json, os, sys, tempfile, threading, unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import server as S  # noqa: E402
import taskstore  # noqa: E402


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = (S.PORT, S._STORE["s"])
        S._STORE["s"] = taskstore.Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        S.PORT = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        S.PORT, S._STORE["s"] = cls.old

    def call(self, method, path, token, body=None):
        c = http.client.HTTPConnection("127.0.0.1", S.PORT, timeout=10)
        c.request(method, path, body=json.dumps(body or {}).encode() if method == "POST" else None,
                  headers={"Host": f"127.0.0.1:{S.PORT}", "X-AI-Token": token, "Content-Type": "application/json"})
        r = c.getresponse(); r.read(); c.close()
        return r.status

    def test_records_actions_and_refusals_without_secrets(self):
        tid = S.store().create("aider", "x", repo="R")
        self.assertEqual(self.call("POST", f"/api/task/{tid}/cancel", S.TOKEN), 200)
        self.assertEqual(self.call("GET", "/api/status", "wrong-token-value-123"), 401)
        self.assertEqual(self.call("GET", "/api/status", S.TOKEN), 200)       # reads are not audited
        log = S.store().audit_log()
        actions = [(r["actor"], r["action"], r["status"]) for r in log]
        self.assertIn(("local", f"POST /api/task/{tid}/cancel", 200), actions)
        self.assertIn(("local", "GET /api/status", 401), actions)
        self.assertNotIn(("local", "GET /api/status", 200), actions)
        dump = json.dumps(log)
        self.assertNotIn(S.TOKEN, dump)
        self.assertNotIn("wrong-token-value-123", dump)

    def test_audit_endpoint(self):
        self.call("GET", "/api/status", "nope-nope-nope")
        c = http.client.HTTPConnection("127.0.0.1", S.PORT, timeout=10)
        c.request("GET", "/api/audit", headers={"Host": f"127.0.0.1:{S.PORT}", "X-AI-Token": S.TOKEN})
        rows = json.loads(c.getresponse().read())
        self.assertTrue(any(r["status"] == 401 for r in rows))


if __name__ == "__main__":
    unittest.main()


class SettingsAndDevices(unittest.TestCase):
    def setUp(self):
        self.old_run = S.RUN
        S.RUN = tempfile.mkdtemp()

    def tearDown(self):
        S.RUN = self.old_run

    def test_settings_has_no_secret_values(self):
        os.environ["KD_TEST_FAKE_KEY"] = "sk-should-never-appear-123456789"
        try:
            st = S.settings_api()
        finally:
            os.environ.pop("KD_TEST_FAKE_KEY")
        dump = json.dumps(st)
        self.assertNotIn("sk-should-never-appear", dump)
        self.assertTrue(st["providers"])
        self.assertIn("key_set", st["providers"][0])

    def test_add_and_revoke_device_store_only_hashes(self):
        d = S.add_device("phone")
        self.assertGreaterEqual(len(d["token"]), 40)
        stored = open(os.path.join(S.RUN, "devices.json")).read()
        self.assertNotIn(d["token"], stored)
        import hashlib
        self.assertIn(hashlib.sha256(d["token"].encode()).hexdigest(), stored)
        self.assertEqual([x["name"] for x in S.settings_api()["remote"]["devices"]], ["phone"])
        S.revoke_device("phone")
        self.assertEqual(S.settings_api()["remote"]["devices"], [])
        with self.assertRaises(KeyError):
            S.revoke_device("phone")
        with self.assertRaises(ValueError):
            S.add_device("bad name!")


class BenchApi(unittest.TestCase):
    def test_reports_recorded_runs_only(self):
        import agent_registry
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "r.json")
        json.dump({"aider|m|1": {"agent": "aider", "task": "1", "model": "m", "pass": True, "seconds": 9, "date": "2026-12-22", "note": "x"}}, open(p, "w"))
        old = agent_registry.BENCH
        agent_registry.BENCH = [p, os.path.join(tmp, "missing.json")]
        try:
            b = S.bench_api()
        finally:
            agent_registry.BENCH = old
        self.assertEqual(b["runs"], [{"agent": "aider", "task": "1", "model": "m", "pass": True, "seconds": 9, "timeout": None, "date": "2026-12-22"}])
        self.assertIn("1", b["tasks"])
