"""Tests for the Responses API (/v1/responses) layer of the gateway. Fake upstream, no network/keys.
Run: python -m unittest discover tools/tests"""
import http.client, json, os, sys, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gateway  # noqa: E402
import tempfile as _tf  # noqa: E402
gateway.LOG = __import__('os').path.join(_tf.mkdtemp(), 'gateway.log')   # keep test traffic out of the real log

CHAT_TEXT = {"choices": [{"message": {"role": "assistant", "content": "OK"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}}
CHAT_TOOL = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
    {"id": "call_9", "type": "function", "function": {"name": "shell", "arguments": "{\"cmd\":\"ls\"}"}}]}}],
    "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}}
SSE_CHAT = (b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"f","arguments":"{}"}}]}}]}\n\n'
            b'data: [DONE]\n\n')


def upstream(reply):
    """Fake chat provider. Records request bodies in .seen; replies with `reply` (dict -> JSON, bytes -> SSE if stream asked)."""
    seen = []

    class Hd(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            d = json.dumps({"data": [{"id": "m1"}]}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if isinstance(reply, bytes):
                self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers(); self.wfile.write(reply)
                return
            d = json.dumps(reply).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1", seen


class TranslateTests(unittest.TestCase):
    def test_string_input_and_instructions(self):
        b = gateway.responses_to_chat({"instructions": "be brief", "input": "hi", "max_output_tokens": 50, "stream": True})
        self.assertEqual(b["messages"], [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}])
        self.assertEqual(b["max_tokens"], 50)
        self.assertFalse(b["stream"])

    def test_items_message_function_call_and_output(self):
        b = gateway.responses_to_chat({"input": [
            {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "rules"}]},
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "list"}, {"type": "input_text", "text": " files"}]},
            {"type": "reasoning", "summary": []},
            {"type": "function_call", "call_id": "c1", "name": "shell", "arguments": "{\"cmd\":\"ls\"}"},
            {"type": "function_call", "call_id": "c2", "name": "shell", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c1", "output": "a.txt"},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "done"}]},
        ]})
        m = b["messages"]
        self.assertEqual(m[0], {"role": "system", "content": "rules"})
        self.assertEqual(m[1], {"role": "user", "content": "list files"})
        self.assertEqual([c["id"] for c in m[2]["tool_calls"]], ["c1", "c2"])   # consecutive calls merged into one assistant turn
        self.assertEqual(m[3], {"role": "tool", "tool_call_id": "c1", "content": "a.txt"})
        self.assertEqual(m[4], {"role": "assistant", "content": "done"})
        self.assertEqual(len(m), 5)

    def test_tools_only_functions_kept_and_tool_choice(self):
        b = gateway.responses_to_chat({"input": "x", "tools": [
            {"type": "function", "name": "shell", "description": "run", "parameters": {"type": "object"}},
            {"type": "web_search"}, {"type": "local_shell"}, {"type": "custom", "name": "apply_patch"}],
            "tool_choice": {"type": "function", "name": "shell"}})
        self.assertEqual(b["tools"], [{"type": "function", "function": {"name": "shell", "description": "run", "parameters": {"type": "object"}}}])
        self.assertEqual(b["tool_choice"], {"type": "function", "function": {"name": "shell"}})
        b = gateway.responses_to_chat({"input": "x", "tools": [{"type": "web_search"}], "tool_choice": "auto"})
        self.assertNotIn("tools", b)
        self.assertNotIn("tool_choice", b)

    def test_chat_to_response_text_and_tool_call(self):
        r = gateway.chat_to_response(CHAT_TEXT, "m1")
        self.assertEqual((r["object"], r["status"]), ("response", "completed"))
        self.assertEqual(r["output"][0]["content"][0]["text"], "OK")
        self.assertEqual(r["usage"], {"input_tokens": 5, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1,
                                      "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 6})
        r = gateway.chat_to_response(CHAT_TOOL, "m1")
        self.assertEqual([o["type"] for o in r["output"]], ["function_call"])
        self.assertEqual((r["output"][0]["call_id"], r["output"][0]["name"]), ("call_9", "shell"))

    def test_sse_event_order(self):
        names = [n for n, _ in gateway.response_sse(gateway.chat_to_response(CHAT_TEXT, "m1"))]
        self.assertEqual(names, ["response.created", "response.in_progress", "response.output_item.added", "response.content_part.added",
                                 "response.output_text.delta", "response.output_text.done", "response.content_part.done",
                                 "response.output_item.done", "response.completed"])
        ev = list(gateway.response_sse(gateway.chat_to_response(CHAT_TOOL, "m1")))
        self.assertEqual([n for n, _ in ev], ["response.created", "response.in_progress", "response.output_item.added",
                                              "response.function_call_arguments.delta", "response.function_call_arguments.done",
                                              "response.output_item.done", "response.completed"])
        self.assertEqual([d["sequence_number"] for _, d in ev], list(range(len(ev))))
        self.assertEqual(ev[3][1]["delta"], "{\"cmd\":\"ls\"}")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.servers = []
        self._old = (gateway.POOL, gateway.TOKEN, gateway.PORT)

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
        gateway.POOL, gateway.TOKEN, gateway.PORT = self._old

    def start(self, reply):
        up, url, seen = upstream(reply)
        self.servers.append(up)
        cfg = {"strategy": "balanced", "providers": [{"name": "fake", "base_url": url, "key_env": "K", "keyless": True, "model_prefer": ["m1"]}]}
        gateway.POOL, gateway.TOKEN = gateway.Pool(cfg, env={}), "secret"
        gw = ThreadingHTTPServer(("127.0.0.1", 0), gateway.H)
        gateway.PORT = gw.server_address[1]
        threading.Thread(target=gw.serve_forever, daemon=True).start()
        self.servers.append(gw)
        return seen

    def call(self, method, path, body=None, key="secret", host=None):
        c = http.client.HTTPConnection("127.0.0.1", gateway.PORT, timeout=10)
        h = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if host:
            h["Host"] = host
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        return r.status, r.getheader("Content-Type"), r.read()

    def test_non_stream_response(self):
        seen = self.start(CHAT_TEXT)
        st, _, raw = self.call("POST", "/v1/responses", {"model": "auto", "input": "hi", "instructions": "s"})
        r = json.loads(raw)
        self.assertEqual(st, 200)
        self.assertEqual((r["object"], r["output"][0]["content"][0]["text"], r["usage"]["total_tokens"]), ("response", "OK", 6))
        self.assertEqual(seen[0]["messages"][-1], {"role": "user", "content": "hi"})
        self.assertEqual(seen[0]["model"], "m1")
        self.assertFalse(seen[0]["stream"])

    def test_stream_response_is_sse_with_function_call(self):
        self.start(CHAT_TOOL)
        st, ct, raw = self.call("POST", "/v1/responses", {"model": "fake:m1", "stream": True, "input": "x",
                                                         "tools": [{"type": "function", "name": "shell", "parameters": {}}, {"type": "web_search"}]})
        self.assertEqual(st, 200)
        self.assertIn("text/event-stream", ct)
        events = [json.loads(l[6:]) for l in raw.decode().splitlines() if l.startswith("data: ")]
        self.assertEqual(events[0]["type"], "response.created")
        self.assertEqual(events[-1]["type"], "response.completed")
        self.assertEqual(events[-1]["response"]["output"][0]["name"], "shell")
        self.assertIn("event: response.function_call_arguments.done", raw.decode())

    def test_chat_completions_stream_with_tool_calls_passes_through_unchanged(self):
        self.start(SSE_CHAT)
        st, ct, raw = self.call("POST", "/v1/chat/completions", {"model": "auto", "stream": True, "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual((st, raw), (200, SSE_CHAT))

    def test_models_and_auth_checks_still_work(self):
        self.start(CHAT_TEXT)
        st, _, raw = self.call("GET", "/v1/models")
        self.assertEqual(st, 200)
        self.assertEqual([m["id"] for m in json.loads(raw)["data"]], ["auto", "local", "cloud"])
        self.assertEqual(self.call("POST", "/v1/responses", {"input": "x"}, key="wrong")[0], 401)
        self.assertEqual(self.call("POST", "/v1/responses", {"input": "x"}, host="evil.example:80")[0], 403)
        self.assertEqual(self.call("POST", "/v1/nope", {})[0], 404)


if __name__ == "__main__":
    unittest.main()
