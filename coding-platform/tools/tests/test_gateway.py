"""Gateway tests: real HTTP servers play the providers (no internet, no keys). Run: python -m unittest discover tools/tests"""
import json, os, sys, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gateway  # noqa: E402
import tempfile as _tf  # noqa: E402
gateway.LOG = __import__('os').path.join(_tf.mkdtemp(), 'gateway.log')   # keep test traffic out of the real log


def fake_provider(script):
    """script: list of (status, headers, body) consumed per chat request; last one repeats. Returns (server, base_url, hits)."""
    class Hits(list):
        auth = None

    hits = Hits()
    hits.auth = []          # Authorization header seen on each chat request (None when absent)

    class Hd(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            d = json.dumps({"data": [{"id": "big-coder"}, {"id": "other"}]}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n))
            hits.append(body["model"])
            hits.auth.append(self.headers.get("Authorization"))
            st, hd, b = script[min(len(hits) - 1, len(script) - 1)]
            d = json.dumps(b).encode()
            self.send_response(st)
            for k, v in hd.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1", hits


OK = (200, {}, {"choices": [{"message": {"content": "hi"}}], "usage": {"total_tokens": 7}})


def cfg_for(*provs, **kw):
    return {"strategy": "balanced", "providers": list(provs), **kw}


class Clock:
    def __init__(self):
        self.t = 1_700_000_000.0

    def __call__(self):
        return self.t


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown()

    def prov(self, name, script, **extra):
        srv, url, hits = fake_provider(script)
        self.servers.append(srv)
        p = {"name": name, "base_url": url, "key_env": f"K_{name}", "model_prefer": ["big"], "trains_on_prompts": False, **extra}
        return p, hits

    def run_forward(self, pool, mode="auto", wait=0, local_only=False, sleep=None):
        resp, p, model = gateway.forward(pool, {"messages": [{"role": "user", "content": "x"}]}, mode, local_only, wait,
                                         **({"sleep": sleep} if sleep else {}))
        resp.read(); resp.close()
        return p["name"], model

    def test_fails_over_on_429_and_recovers_after_cooldown(self):
        a, ha = self.prov("a", [(429, {"Retry-After": "30"}, {}), OK])
        b, hb = self.prov("b", [OK])
        clk = Clock()
        pool = gateway.Pool(cfg_for(a, b), env={"K_a": "x", "K_b": "y"}, now=clk)
        self.assertEqual(self.run_forward(pool)[0], "b")          # a throttled -> b answers
        self.assertEqual(self.run_forward(pool)[0], "b")          # a still cooling, not even tried
        self.assertEqual(len(ha), 1)
        clk.t += 31                                                 # cooldown over: back to the higher-priority provider
        self.assertEqual(self.run_forward(pool)[0], "a")

    def test_daily_quota_message_cools_until_utc_midnight(self):
        a, _ = self.prov("a", [(429, {}, {"error": "daily quota exceeded"})])
        b, _ = self.prov("b", [OK])
        clk = Clock()
        pool = gateway.Pool(cfg_for(a, b), env={"K_a": "x", "K_b": "y"}, now=clk)
        self.run_forward(pool)
        self.assertGreater(pool.s("a")["cool_until"] - clk.t, 0)
        self.assertLessEqual(pool.s("a")["cool_until"], gateway.utc_midnight_after(clk.t))

    def test_server_errors_back_off_exponentially(self):
        a, _ = self.prov("a", [(500, {}, {})])
        pool = gateway.Pool(cfg_for(a), env={"K_a": "x"}, now=Clock())
        pool.fail(pool.providers()[0], 500)
        c1 = pool.s("a")["cool_until"] - pool.now()
        pool.fail(pool.providers()[0], 500)
        c2 = pool.s("a")["cool_until"] - pool.now()
        self.assertEqual((c1, c2), (30, 60))

    def test_provider_without_key_is_skipped(self):
        a, ha = self.prov("a", [OK])
        b, _ = self.prov("b", [OK])
        pool = gateway.Pool(cfg_for(a, b), env={"K_b": "y"}, now=Clock())
        self.assertEqual(self.run_forward(pool)[0], "b")
        self.assertEqual(ha, [])

    def test_keyless_provider_is_usable_and_sends_no_auth_header(self):
        a, ha = self.prov("a", [OK], keyless=True)
        pool = gateway.Pool(cfg_for(a), env={})                     # no K_a in the environment
        self.assertTrue(pool.usable(a))
        self.assertEqual(self.run_forward(pool)[0], "a")
        self.assertEqual(ha.auth, [None])                           # no Authorization header at all

    def test_keyless_provider_429_cools_down_and_next_provider_answers(self):
        a, ha = self.prov("a", [(429, {"Retry-After": "30"}, {}), OK], keyless=True)
        b, hb = self.prov("b", [OK])
        clk = Clock()
        pool = gateway.Pool(cfg_for(a, b), env={"K_b": "y"}, now=clk)
        self.assertEqual(self.run_forward(pool)[0], "b")            # a throttled -> b answers
        self.assertEqual(self.run_forward(pool)[0], "b")            # a cooling, not retried
        self.assertEqual(len(ha), 1)
        self.assertEqual(hb.auth, ["Bearer y", "Bearer y"])         # keyed provider still authenticates
        clk.t += 31
        self.assertEqual(self.run_forward(pool)[0], "a")            # back after the cooldown

    def test_training_tier_needs_opt_in(self):
        a, ha = self.prov("a", [OK], trains_on_prompts=True)
        pool = gateway.Pool(cfg_for(a), env={"K_a": "x"}, now=Clock())
        with self.assertRaises(gateway.GatewayError) as cm:
            self.run_forward(pool)
        self.assertEqual(cm.exception.status, 503)
        self.assertEqual(ha, [])
        pool2 = gateway.Pool(cfg_for(a), env={"K_a": "x", "AI_ALLOW_TRAINING_TIERS": "1"}, now=Clock())
        self.assertEqual(self.run_forward(pool2)[0], "a")

    def test_spend_risk_needs_opt_in(self):
        a, ha = self.prov("a", [OK], spend_risk_level="paid_after_free")
        pool = gateway.Pool(cfg_for(a), env={"K_a": "x"}, now=Clock())
        with self.assertRaises(gateway.GatewayError) as cm:
            self.run_forward(pool)
        self.assertEqual(cm.exception.status, 503)
        self.assertEqual(ha, [])                                     # a provider that can bill is never called silently
        pool2 = gateway.Pool(cfg_for(a), env={"K_a": "x", "AI_ALLOW_SPEND_RISK": "1"}, now=Clock())
        self.assertEqual(self.run_forward(pool2)[0], "a")

    def test_local_only_never_uses_cloud(self):
        a, ha = self.prov("a", [OK])
        loc, hl = self.prov("loc", [OK], local=True, key_env=None)
        pool = gateway.Pool(cfg_for(a, loc), env={"K_a": "x"}, now=Clock())
        self.assertEqual(self.run_forward(pool, local_only=True)[0], "loc")
        self.assertEqual(ha, [])

    def test_waits_for_cooldown_then_continues(self):
        a, _ = self.prov("a", [(429, {"Retry-After": "20"}, {}), OK])
        clk = Clock()
        pool = gateway.Pool(cfg_for(a), env={"K_a": "x"}, now=clk)
        slept = []

        def fake_sleep(s):
            slept.append(s)
            clk.t += s

        self.assertEqual(self.run_forward(pool, wait=60, sleep=fake_sleep)[0], "a")
        self.assertTrue(slept and 19 < slept[0] < 22)

    def test_gives_up_with_retry_after_when_wait_is_short(self):
        a, _ = self.prov("a", [(429, {"Retry-After": "500"}, {})])
        pool = gateway.Pool(cfg_for(a), env={"K_a": "x"}, now=Clock())
        with self.assertRaises(gateway.GatewayError) as cm:
            self.run_forward(pool, wait=5)
        self.assertEqual(cm.exception.status, 429)
        self.assertGreater(cm.exception.retry_after, 400)

    def test_request_budget_stops_work(self):
        a, ha = self.prov("a", [OK])
        pool = gateway.Pool(cfg_for(a), env={"K_a": "x", "AI_BUDGET_REQUESTS": "2"}, now=Clock())
        self.run_forward(pool); self.run_forward(pool)
        with self.assertRaises(gateway.GatewayError) as cm:
            self.run_forward(pool)
        self.assertIn("budget", cm.exception.msg)
        self.assertEqual(len(ha), 2)

    def test_local_rpm_limit_avoids_hitting_provider(self):
        a, ha = self.prov("a", [OK], rpm=1)
        b, _ = self.prov("b", [OK])
        pool = gateway.Pool(cfg_for(a, b), env={"K_a": "x", "K_b": "y"}, now=Clock())
        self.assertEqual(self.run_forward(pool)[0], "a")
        self.assertEqual(self.run_forward(pool)[0], "b")   # a's per-minute allowance used up
        self.assertEqual(len(ha), 1)

    def test_bad_request_tries_next_without_cooldown(self):
        a, _ = self.prov("a", [(400, {}, {"error": "context too long"})])
        b, _ = self.prov("b", [OK])
        pool = gateway.Pool(cfg_for(a, b), env={"K_a": "x", "K_b": "y"}, now=Clock())
        self.assertEqual(self.run_forward(pool)[0], "b")
        self.assertEqual(pool.s("a")["cool_until"], 0)

    def test_model_preference_and_filter(self):
        pool = gateway.Pool(cfg_for(), env={}, now=Clock())
        p = {"name": "x", "model_prefer": ["coder.*:free", ":free$"], "model_filter": ":free$"}
        self.assertEqual(pool.choose_model(p, ["paid-coder", "z:free", "qwen-coder:free"]), "qwen-coder:free")

    def test_cloudflare_style_url_needs_account_env(self):
        p = {"name": "cf", "base_url": "https://x/${ACC}/v1", "key_env": "T"}
        self.assertFalse(gateway.Pool(cfg_for(p), env={"T": "k"}).usable(p))
        pool = gateway.Pool(cfg_for(p), env={"T": "k", "ACC": "abc"})
        self.assertTrue(pool.usable(p))
        self.assertEqual(pool.url(p), "https://x/abc/v1")


if __name__ == "__main__":
    unittest.main()
