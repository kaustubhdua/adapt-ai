"""Remote UI access (UI on Vercel, engine local): off by default; allowed origin + remote token only; Host check kept."""
import http.client, json, os, sys, tempfile, threading, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import server as S  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

ORIGIN = "https://kd-test.vercel.app"
RTOK = "r" * 43


class Remote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_run, cls.old_port = S.RUN, S.PORT
        S.RUN = tempfile.mkdtemp()
        cls.old_store = S._STORE["s"]
        import taskstore
        S._STORE["s"] = taskstore.Store(os.path.join(S.RUN, "tasks.db"))   # keep audit rows out of the real store
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        S.PORT = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        S.RUN, S.PORT = cls.old_run, cls.old_port
        S._STORE["s"] = cls.old_store

    def setUp(self):
        for f in ("remote.json", "remote-token.txt"):
            p = os.path.join(S.RUN, f)
            if os.path.exists(p):
                os.remove(p)

    def enable(self):
        # written the way PowerShell 5.1 writes it: UTF-8 with a BOM
        open(os.path.join(S.RUN, "remote.json"), "w", encoding="utf-8-sig").write(json.dumps({"origins": [ORIGIN]}))
        open(os.path.join(S.RUN, "remote-token.txt"), "w", encoding="ascii").write(RTOK)

    def req(self, method, path, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", S.PORT, timeout=10)
        h = {"Host": host or f"127.0.0.1:{S.PORT}"}
        h.update(headers or {})
        c.request(method, path, headers=h)
        r = c.getresponse(); r.read(); c.close()
        return r.status, r.getheader("Access-Control-Allow-Origin")

    def test_off_by_default(self):
        self.assertEqual(self.req("GET", "/api/status", {"Origin": ORIGIN, "X-AI-Token": RTOK})[0], 403)
        self.assertEqual(self.req("OPTIONS", "/api/status", {"Origin": ORIGIN})[0], 403)

    def test_allowed_origin_with_remote_token(self):
        self.enable()
        self.assertEqual(self.req("OPTIONS", "/api/status", {"Origin": ORIGIN}), (204, ORIGIN))
        self.assertEqual(self.req("GET", "/api/status", {"Origin": ORIGIN, "X-AI-Token": RTOK}), (200, ORIGIN))

    def test_rejections(self):
        self.enable()
        self.assertEqual(self.req("GET", "/api/status", {"Origin": ORIGIN, "X-AI-Token": "nope"})[0], 401)
        self.assertEqual(self.req("GET", "/api/status", {"Origin": ORIGIN, "X-AI-Token": S.TOKEN})[0], 401)   # local token not valid remotely
        self.assertEqual(self.req("GET", "/api/status", {"X-AI-Token": RTOK})[0], 401)                      # remote token not valid locally
        self.assertEqual(self.req("GET", "/api/status", {"Origin": "https://evil.example", "X-AI-Token": RTOK})[0], 403)
        self.assertEqual(self.req("GET", "/", {"Origin": ORIGIN})[0], 403)                                   # only /api from remote
        self.assertEqual(self.req("GET", "/api/status", {"Origin": ORIGIN, "X-AI-Token": RTOK}, host="attacker.example")[0], 403)

    def test_tunnel_never_gets_the_local_page_or_token(self):
        tunnel = {"Cf-Ray": "8f00", "Cf-Connecting-Ip": "203.0.113.9"}
        self.assertEqual(self.req("GET", "/", tunnel)[0], 403)                                       # remote off
        self.enable()
        self.assertEqual(self.req("GET", "/", tunnel)[0], 403)                                       # remote on, no origin
        self.assertEqual(self.req("GET", "/api/status", dict(tunnel, **{"X-AI-Token": S.TOKEN}))[0], 403)
        self.assertEqual(self.req("GET", "/api/status", dict(tunnel, **{"Origin": ORIGIN, "X-AI-Token": RTOK})), (200, ORIGIN))

    def test_short_token_disables_remote(self):
        self.enable()
        open(os.path.join(S.RUN, "remote-token.txt"), "w").write("short")
        self.assertEqual(self.req("GET", "/api/status", {"Origin": ORIGIN, "X-AI-Token": "short"})[0], 403)


if __name__ == "__main__":
    unittest.main()


class Devices(unittest.TestCase):
    """Per-device tokens (only hashes stored), revocation, and per-device rate limits."""
    @classmethod
    def setUpClass(cls):
        cls.old_run, cls.old_port = S.RUN, S.PORT
        S.RUN = tempfile.mkdtemp()
        cls.old_store = S._STORE["s"]
        import taskstore
        S._STORE["s"] = taskstore.Store(os.path.join(S.RUN, "tasks.db"))   # keep audit rows out of the real store
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        S.PORT = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        open(os.path.join(S.RUN, "remote.json"), "w", encoding="utf-8-sig").write(json.dumps({"origins": [ORIGIN]}))

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        S.RUN, S.PORT = cls.old_run, cls.old_port
        S._STORE["s"] = cls.old_store

    def devices(self, rows):
        open(os.path.join(S.RUN, "devices.json"), "w", encoding="utf-8-sig").write(json.dumps({"devices": rows}))

    def call(self, tok, method="GET", path="/api/status"):
        c = http.client.HTTPConnection("127.0.0.1", S.PORT, timeout=10)
        c.request(method, path, body=b"{}" if method == "POST" else None,
                  headers={"Host": f"127.0.0.1:{S.PORT}", "Origin": ORIGIN, "X-AI-Token": tok, "Content-Type": "application/json"})
        r = c.getresponse(); r.read(); c.close()
        return r.status, r.getheader("Retry-After")

    def test_device_token_by_hash_and_revocation(self):
        import hashlib
        tok = "d" * 40
        self.devices([{"name": "laptop", "sha256": hashlib.sha256(tok.encode()).hexdigest()}])
        self.assertEqual(S.remote_device(tok), "laptop")
        self.assertEqual(self.call(tok)[0], 200)
        self.assertEqual(self.call("e" * 40)[0], 401)
        self.devices([{"name": "laptop", "sha256": hashlib.sha256(tok.encode()).hexdigest(), "revoked": True}])
        self.assertEqual(self.call(tok)[0], 403)          # no device left: remote access is off
        self.assertNotIn(tok, open(os.path.join(S.RUN, "devices.json")).read())

    def test_rate_limit_per_device(self):
        import hashlib
        tok = "f" * 40
        self.devices([{"name": "phone", "sha256": hashlib.sha256(tok.encode()).hexdigest()}])
        old = S.RATE_WORK
        S.RATE_WORK = S.RateLimit(60, 2)                   # 2 task starts in a burst, then 1 per second
        try:
            codes = [self.call(tok, "POST", "/api/task")[0] for _ in range(3)]
        finally:
            S.RATE_WORK = old
        self.assertEqual(codes[2], 429)
        self.assertNotEqual(codes[0], 429)

    def test_bucket_refills(self):
        rl = S.RateLimit(60, 1)
        self.assertEqual(rl.take("k", now=100.0), 0)
        self.assertGreater(rl.take("k", now=100.1), 0)
        self.assertEqual(rl.take("k", now=101.2), 0)


class DevicesRemoteRefused(Devices):
    def test_remote_device_cannot_create_devices(self):
        import hashlib
        tok = "g" * 40
        self.devices([{"name": "tablet", "sha256": hashlib.sha256(tok.encode()).hexdigest()}])
        self.assertEqual(self.call(tok, "POST", "/api/devices")[0], 403)
        self.assertEqual(self.call(tok, "POST", "/api/devices/revoke")[0], 403)


class TerminalRemoteRefused(Devices):
    def test_remote_device_cannot_use_the_terminal(self):
        import hashlib
        tok = "h" * 40
        self.devices([{"name": "tablet", "sha256": hashlib.sha256(tok.encode()).hexdigest()}])
        self.assertEqual(self.call(tok, "POST", "/api/terminal")[0], 403)
