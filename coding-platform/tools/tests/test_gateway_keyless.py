"""Keyless provider tests (OVH-style anonymous endpoint). Fake upstream, no network."""
import json, os, re, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gateway  # noqa: E402
import tempfile as _tf  # noqa: E402
gateway.LOG = __import__('os').path.join(_tf.mkdtemp(), 'gateway.log')   # keep test traffic out of the real log
from test_gateway import fake_provider, OK, cfg_for, Clock  # noqa: E402

CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "providers.json")


class KeylessTests(unittest.TestCase):
    def setUp(self):
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown()

    def prov(self, name, **extra):
        srv, url, hits = fake_provider([OK])
        self.servers.append(srv)
        return {"name": name, "base_url": url, "key_env": f"K_{name}", "model_prefer": ["big"], **extra}, hits

    def go(self, pool):
        resp, p, _ = gateway.forward(pool, {"messages": []}, "auto", False, 0)
        resp.read(); resp.close()
        return p["name"]

    def test_keyless_rpm_enforced_then_next_provider(self):
        a, ha = self.prov("ovh", keyless=True, rpm=2, trains_on_prompts=False)
        b, hb = self.prov("backup", trains_on_prompts=False)
        pool = gateway.Pool(cfg_for(a, b), env={"K_backup": "k"}, now=Clock())
        self.assertEqual([self.go(pool) for _ in range(3)], ["ovh", "ovh", "backup"])   # 3rd would exceed 2/min
        self.assertEqual(ha.auth, [None, None])                                          # no Authorization header sent

    def test_auto_skips_training_keyless_without_opt_in(self):
        a, ha = self.prov("trainer", keyless=True, trains_on_prompts=True)
        b, hb = self.prov("clean", keyless=True, trains_on_prompts=False)
        pool = gateway.Pool(cfg_for(a, b), env={})
        self.assertEqual(self.go(pool), "clean")
        self.assertEqual(len(ha), 0)

    def test_keyed_provider_without_key_stays_unusable(self):
        a, _ = self.prov("kilo")
        self.assertFalse(gateway.Pool(cfg_for(a), env={}).usable(a))

    def test_shipped_ovhcloud_entry(self):
        o = next(p for p in json.load(open(CONFIG, encoding="utf-8"))["providers"] if p["name"] == "ovhcloud")
        self.assertTrue(o["keyless"] and not o["trains_on_prompts"] and o["verified"])
        ids = ["gpt-oss-120b", "Meta-Llama-3_3-70B-Instruct", "Qwen3.5-397B-A17B", "Qwen3.8-27B", "Qwen3.6-27B"]   # seen in the live /models probe
        pool = gateway.Pool({"providers": [o]}, env={})
        self.assertTrue(pool.usable(o))
        self.assertEqual(pool.choose_model(o, ids), "gpt-oss-120b")
        self.assertTrue(all(any(re.search(pat, i, re.I) for i in ids) for pat in o["model_prefer"]))


if __name__ == "__main__":
    unittest.main()
