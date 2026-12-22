import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import router  # noqa: E402

INSTALLED = {"qwen2.5-coder:7b": {}, "qwen2.5-coder:1.5b": {}}
INSTALLED_STRONG = dict(INSTALLED, **{"qwen2.5-coder:14b": {}})
CLOUD_ENV = {"AI_ALLOW_CLOUD": "1", "AI_CLOUD_MODEL": "openrouter/some-model", "OPENROUTER_API_KEY": "x"}


class RouterTests(unittest.TestCase):
    def test_easy_goes_local_fast(self):
        r = router.route("write a function that reverses a string", env={}, installed=INSTALLED)
        self.assertEqual(r["tier"], "local-fast")
        self.assertFalse(r["cloud"])

    def test_hard_without_cloud_uses_strong_if_installed(self):
        r = router.route("redesign the architecture", env={}, installed=INSTALLED_STRONG)
        self.assertEqual(r["tier"], "local-strong")

    def test_hard_without_strong_falls_back_and_explains(self):
        r = router.route("redesign the architecture", env={}, installed=INSTALLED)
        self.assertEqual(r["tier"], "local-fast")
        self.assertIn("no stronger option", r["reason"])

    def test_cloud_needs_all_three_switches(self):
        for missing in ("AI_ALLOW_CLOUD", "AI_CLOUD_MODEL", "OPENROUTER_API_KEY"):
            env = dict(CLOUD_ENV)
            env.pop(missing)
            r = router.route("redesign the architecture", hard=True, env=env, installed=INSTALLED)
            self.assertFalse(r["cloud"], missing)

    def test_cloud_when_ready_and_hard(self):
        r = router.route("redesign the architecture", env=CLOUD_ENV, installed=INSTALLED)
        self.assertTrue(r["cloud"])
        self.assertEqual(r["model"], "openrouter/some-model")

    def test_easy_never_cloud_even_if_ready(self):
        r = router.route("fix typo in README", env=CLOUD_ENV, installed=INSTALLED)
        self.assertFalse(r["cloud"])

    def test_forced_model_wins(self):
        r = router.route("anything", force_model="llama3.2:1b", env=CLOUD_ENV, installed=INSTALLED)
        self.assertEqual(r["model"], "llama3.2:1b")

    def test_unknown_provider_is_not_ready(self):
        ready, _, why = router.cloud_status({"AI_ALLOW_CLOUD": "1", "AI_CLOUD_MODEL": "weird/x"})
        self.assertFalse(ready)
        self.assertIn("unknown provider", why)

    def test_forwarded_env_names_are_limited(self):
        self.assertEqual(router.cloud_env_vars("openrouter/m"), ["OPENROUTER_API_KEY"])
        self.assertIn("AWS_SECRET_ACCESS_KEY", router.cloud_env_vars("bedrock/m"))


if __name__ == "__main__":
    unittest.main()
