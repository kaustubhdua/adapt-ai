"""OpenJarvis assistant wiring in tools/server.py: config written once with analytics off, owner's edits kept."""
import os, sys, tempfile, tomllib, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import server as S  # noqa: E402


class AssistantConfig(unittest.TestCase):
    def setUp(self):
        self.old = S.JARVIS_HOME
        S.JARVIS_HOME = tempfile.mkdtemp()

    def tearDown(self):
        S.JARVIS_HOME = self.old

    def test_written_with_analytics_off_and_loopback(self):
        cfg = tomllib.loads(open(S.jarvis_config(), encoding="utf-8").read())
        self.assertFalse(cfg["analytics"]["enabled"])
        self.assertFalse(cfg["telemetry"]["enabled"])
        self.assertEqual(cfg["server"]["host"], "127.0.0.1")
        self.assertEqual(cfg["engine"]["default"], "ollama")

    def test_existing_config_is_not_overwritten(self):
        p = S.jarvis_config()
        open(p, "a", encoding="utf-8").write("# owner edit\n")
        S.jarvis_config()
        self.assertTrue(open(p, encoding="utf-8").read().endswith("# owner edit\n"))

    def test_chat_needs_a_user_message(self):
        with self.assertRaises(ValueError):
            S.jarvis_chat({"messages": []})


if __name__ == "__main__":
    unittest.main()
