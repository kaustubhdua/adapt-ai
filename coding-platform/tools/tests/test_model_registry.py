"""Model probes classify what a provider really returned: native tool calls, text tool calls, or none."""
import json, os, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import model_registry as M  # noqa: E402
import gateway as G  # noqa: E402
import tempfile as _tf  # noqa: E402
G.LOG = __import__('os').path.join(_tf.mkdtemp(), 'gateway.log')   # keep test traffic out of the real log

MODE = {"tool": "native"}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        msg = {"role": "assistant", "content": "OK"}
        if body.get("tools"):
            if MODE["tool"] == "native":
                msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": "write_file", "arguments": "{\"path\": \"hello.txt\", \"content\": \"hi\"}"}}]}
            elif MODE["tool"] == "text":
                msg = {"role": "assistant", "content": "{\"name\": \"write_file\", \"arguments\": {\"path\": \"hello.txt\", \"content\": \"hi\"}}"}
            else:
                msg = {"role": "assistant", "content": "I would write the file."}
        out = json.dumps({"choices": [{"message": msg, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 1}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers()
        self.wfile.write(out)


class Probe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        port = cls.srv.server_address[1]
        cfg = {"providers": [{"name": "fakeprov", "base_url": f"http://127.0.0.1:{port}/v1", "key_env": "FAKE_KEY", "trains_on_prompts": False}]}
        cls.old = (M.pool, M.EVIDENCE)
        M.pool = lambda: G.Pool(cfg, env={"FAKE_KEY": "k"}, state_path=os.path.join(tempfile.mkdtemp(), "s.json"))
        M.EVIDENCE = os.path.join(tempfile.mkdtemp(), "models.json")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        M.pool, M.EVIDENCE = cls.old

    def run_mode(self, mode):
        MODE["tool"] = mode
        return M.probe("fakeprov:m1", timeout=10)

    def test_native(self):
        r = self.run_mode("native")
        self.assertTrue(r["inference"]["ok"])
        self.assertEqual(r["tool_calls"]["mode"], "native")
        self.assertEqual(M.status()[0]["verdict"], "works, native tool calls")

    def test_text_tool_call_is_reported_as_repaired_not_native(self):
        self.assertEqual(self.run_mode("text")["tool_calls"]["mode"], "text (repaired by the gateway)")

    def test_no_tool_call(self):
        self.run_mode("none")
        self.assertEqual(M.status()[0]["verdict"], "works for chat, no tool calls")

    def test_unknown_or_keyless_provider_refused(self):
        with self.assertRaises(SystemExit):
            M.probe("nope:m", timeout=5)


if __name__ == "__main__":
    unittest.main()
