"""Tests for /v1/messages (Anthropic API), count_tokens and true upstream streaming. Fake upstream, no network/keys."""
import http.client, json, os, sys, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gateway  # noqa: E402
import tempfile as _tf  # noqa: E402
gateway.LOG = __import__('os').path.join(_tf.mkdtemp(), 'gateway.log')   # keep test traffic out of the real log


def sse(*chunks):
    return b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"


def d(delta=None, fin=None, **kw):
    return {"choices": [{"delta": delta or {}, "finish_reason": fin}], **kw}


TEXT_STREAM = sse(d({"content": "Hel"}), d({"content": "lo"}), d({}, "stop"),
                  {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}})
TOOL_STREAM = sse(d({"content": "ok "}), d({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "shell", "arguments": "{\"cmd\":"}}]}),
                  d({"tool_calls": [{"index": 0, "function": {"arguments": "\"ls\"}"}}]}), d({}, "tool_calls"),
                  {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14}})
JSON_REPLY = {"choices": [{"message": {"role": "assistant", "content": "hi", "tool_calls": [
    {"id": "c7", "type": "function", "function": {"name": "f", "arguments": "{\"a\":1}"}}]}, "finish_reason": "tool_calls"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}}


def upstream(reply, gate=None):
    """Chat provider fake. bytes reply = SSE (sent only when stream=true, else a plain JSON error-free echo); dict = always JSON.
    gate: Event; when given, SSE is sent in two halves and the second waits for gate (proves we forward chunks as they arrive)."""
    seen = []

    class Hd(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            x = json.dumps({"data": [{"id": "m1"}]}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(x))); self.end_headers(); self.wfile.write(x)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if isinstance(reply, bytes) and body.get("stream"):
                self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
                parts = reply.split(b"\n\n", 1) if gate else [reply]
                self.wfile.write(parts[0] + (b"\n\n" if gate else b"")); self.wfile.flush()
                if gate:
                    gate.wait(5)
                    self.wfile.write(parts[1]); self.wfile.flush()
                return
            x = json.dumps(reply if isinstance(reply, dict) else JSON_REPLY).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(x))); self.end_headers(); self.wfile.write(x)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1", seen


def parse_sse(raw):
    return [json.loads(l[6:]) for l in raw.decode().splitlines() if l.startswith("data: ")]


class TranslateTests(unittest.TestCase):
    def test_request_translation(self):
        b = gateway.messages_to_chat({
            "model": "claude-sonnet-4-5", "max_tokens": 99, "stop_sequences": ["X"], "temperature": 0.2,
            "system": [{"type": "text", "text": "be ", "cache_control": {"type": "ephemeral"}}, {"type": "text", "text": "brief"}],
            "tools": [{"name": "shell", "description": "run", "input_schema": {"type": "object"}}, {"type": "web_search_20250305", "name": "ws"}],
            "tool_choice": {"type": "any"},
            "messages": [
                {"role": "user", "content": "go"},
                {"role": "assistant", "content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "ok"},
                                                   {"type": "tool_use", "id": "t1", "name": "shell", "input": {"cmd": "ls"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "a.txt"}]},
                                              {"type": "text", "text": "next"}]}]})
        m = b["messages"]
        self.assertEqual(m[0], {"role": "system", "content": "be brief"})
        self.assertEqual(m[2]["tool_calls"][0]["function"], {"name": "shell", "arguments": "{\"cmd\": \"ls\"}"})
        self.assertEqual(m[2]["content"], "ok")
        self.assertEqual(m[3], {"role": "tool", "tool_call_id": "t1", "content": "a.txt"})
        self.assertEqual(m[4], {"role": "user", "content": "next"})
        self.assertEqual(b["tools"], [{"type": "function", "function": {"name": "shell", "description": "run", "parameters": {"type": "object"}}}])
        self.assertEqual((b["tool_choice"], b["max_tokens"], b["stop"], b["temperature"]), ("required", 99, ["X"], 0.2))
        b = gateway.messages_to_chat({"messages": [], "tools": [{"name": "a", "input_schema": {}}], "tool_choice": {"type": "tool", "name": "a"}})
        self.assertEqual(b["tool_choice"], {"type": "function", "function": {"name": "a"}})

    def test_response_translation(self):
        r = gateway.chat_to_message(JSON_REPLY, "claude-x")
        self.assertEqual([c["type"] for c in r["content"]], ["text", "tool_use"])
        self.assertEqual(r["content"][1]["input"], {"a": 1})
        self.assertEqual((r["stop_reason"], r["usage"], r["model"]), ("tool_use", {"input_tokens": 3, "output_tokens": 2}, "claude-x"))
        self.assertEqual(gateway.chat_to_message({"choices": [{"message": {"content": "x"}, "finish_reason": "length"}]}, "m")["stop_reason"], "max_tokens")

    def test_anth_stream_events(self):
        tr = gateway.AnthStream("claude-x")
        ev = tr.start()
        for c in iter(gateway.iter_chat_sse(__import__("io").BytesIO(TOOL_STREAM))):
            ev += tr.feed(c)
        ev += tr.end()
        self.assertEqual([n for n, _ in ev], ["message_start", "content_block_start", "content_block_delta", "content_block_stop",
                                              "content_block_start", "content_block_delta", "content_block_delta", "content_block_stop",
                                              "message_delta", "message_stop"])
        self.assertEqual(ev[1][1]["content_block"]["type"], "text")
        self.assertEqual(ev[4][1]["content_block"], {"type": "tool_use", "id": "c1", "name": "shell", "input": {}})
        self.assertEqual("".join(e[1]["delta"]["partial_json"] for e in ev if e[0] == "content_block_delta" and "partial_json" in e[1]["delta"]), "{\"cmd\":\"ls\"}")
        self.assertEqual(ev[-2][1]["delta"]["stop_reason"], "tool_use")
        self.assertEqual(ev[-2][1]["usage"], {"input_tokens": 9, "output_tokens": 5})

    def test_resp_stream_tool_events_and_slots(self):
        tr = gateway.RespStream("m")
        ev = tr.start()
        for c in gateway.iter_chat_sse(__import__("io").BytesIO(TOOL_STREAM)):
            ev += tr.feed(c)
        ev += tr.end()
        names = [n for n, _ in ev]
        self.assertEqual(names[-1], "response.completed")
        self.assertEqual(names.count("response.function_call_arguments.delta"), 2)
        out = ev[-1][1]["response"]["output"]
        self.assertEqual([o["type"] for o in out], ["message", "function_call"])
        self.assertEqual(out[1]["arguments"], "{\"cmd\":\"ls\"}")
        # two different ids on the same upstream index become two calls
        tr = gateway.RespStream("m")
        tr.feed(d({"tool_calls": [{"index": 0, "id": "a", "function": {"name": "f", "arguments": "{}"}}]}))
        tr.feed(d({"tool_calls": [{"index": 0, "id": "b", "function": {"name": "g", "arguments": "{}"}}]}))
        self.assertEqual([s["id"] for s in tr.slots], ["a", "b"])

    def test_empty_reply_still_has_a_block(self):
        names = [n for n, _ in gateway.AnthStream("m").end()]
        self.assertEqual(names, ["content_block_start", "content_block_stop", "message_delta", "message_stop"])


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.servers, self._old = [], (gateway.POOL, gateway.TOKEN, gateway.PORT)

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
        gateway.POOL, gateway.TOKEN, gateway.PORT = self._old

    def start(self, reply, gate=None):
        up, url, seen = upstream(reply, gate)
        self.servers.append(up)
        cfg = {"strategy": "balanced", "providers": [{"name": "fake", "base_url": url, "key_env": "K", "keyless": True, "model_prefer": ["m1"]}]}
        gateway.POOL, gateway.TOKEN = gateway.Pool(cfg, env={}), "secret"
        gw = ThreadingHTTPServer(("127.0.0.1", 0), gateway.H)
        gateway.PORT = gw.server_address[1]
        threading.Thread(target=gw.serve_forever, daemon=True).start()
        self.servers.append(gw)
        return seen

    def conn(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", gateway.PORT, timeout=10)
        h = {"Authorization": "Bearer secret", "Content-Type": "application/json", **(headers or {})}
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        return c.getresponse()

    def call(self, method, path, body=None, headers=None):
        r = self.conn(method, path, body, headers)
        return r.status, r.read()

    def test_non_stream_message_and_model_mapping(self):
        seen = self.start(JSON_REPLY)
        st, raw = self.call("POST", "/v1/messages", {"model": "claude-sonnet-4-5", "max_tokens": 50, "system": "s",
                                                     "messages": [{"role": "user", "content": "hi"}]})
        r = json.loads(raw)
        self.assertEqual((st, r["type"], r["model"], r["stop_reason"]), (200, "message", "claude-sonnet-4-5", "tool_use"))
        self.assertEqual(seen[0]["model"], "m1")            # claude-* mapped to the gateway's auto -> real upstream model
        self.assertEqual(seen[0]["messages"][0], {"role": "system", "content": "s"})
        self.assertFalse(seen[0]["stream"])

    def test_stream_message_truly_streams_and_translates(self):
        gate = threading.Event()
        seen = self.start(TEXT_STREAM, gate)
        r = self.conn("POST", "/v1/messages", {"model": "claude-x", "stream": True, "max_tokens": 5, "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(r.status, 200)
        got = b""
        while b"text_delta" not in got:       # the first delta must arrive while upstream is still blocked on the gate
            line = r.readline()
            self.assertTrue(line, "stream ended before first delta")
            got += line
        self.assertFalse(gate.is_set())
        gate.set()
        got += r.read()
        self.assertTrue(seen[0]["stream"])
        ev = parse_sse(got)
        self.assertEqual([e["type"] for e in ev][0], "message_start")
        self.assertEqual(ev[-1]["type"], "message_stop")
        self.assertEqual("".join(e["delta"]["text"] for e in ev if e["type"] == "content_block_delta"), "Hello")
        self.assertIn(b"event: content_block_delta", got)

    def test_stream_responses_truly_streams(self):
        gate = threading.Event()
        self.start(TEXT_STREAM, gate)
        r = self.conn("POST", "/v1/responses", {"model": "auto", "stream": True, "input": "x"})
        got = b""
        while b"output_text.delta" not in got:
            line = r.readline()
            self.assertTrue(line)
            got += line
        self.assertFalse(gate.is_set())
        gate.set()
        got += r.read()
        ev = parse_sse(got)
        self.assertEqual(ev[-1]["type"], "response.completed")
        self.assertEqual(ev[-1]["response"]["output"][0]["content"][0]["text"], "Hello")
        self.assertEqual(ev[-1]["response"]["usage"]["total_tokens"], 6)

    def test_stream_falls_back_when_upstream_returns_json(self):
        self.start(JSON_REPLY)       # dict reply: upstream ignores stream=true
        st, raw = self.call("POST", "/v1/messages", {"model": "claude-x", "stream": True, "max_tokens": 5, "messages": [{"role": "user", "content": "x"}]})
        ev = parse_sse(raw)
        starts = [e["content_block"]["type"] for e in ev if e["type"] == "content_block_start"]
        self.assertEqual((st, starts, ev[-1]["type"]), (200, ["text", "tool_use"], "message_stop"))

    def test_count_tokens_models_auth_and_errors(self):
        self.start(JSON_REPLY)
        st, raw = self.call("POST", "/v1/messages/count_tokens", {"model": "claude-x", "messages": [{"role": "user", "content": "x" * 400}]})
        self.assertEqual(st, 200)
        self.assertTrue(100 <= json.loads(raw)["input_tokens"] <= 130)
        st, raw = self.call("GET", "/v1/models")
        m = json.loads(raw)
        self.assertEqual([x["id"] for x in m["data"]], ["auto", "local", "cloud"])
        self.assertEqual((m["data"][0]["type"], m["has_more"]), ("model", False))
        self.assertEqual(self.call("GET", "/v1/models", headers={"Authorization": "", "x-api-key": "secret"})[0], 200)
        self.assertEqual(self.call("POST", "/v1/messages", {"messages": []}, headers={"Authorization": "Bearer nope"})[0], 401)
        st, raw = self.call("POST", "/v1/messages", "not an object")
        self.assertEqual((st, json.loads(raw)["type"]), (400, "error"))


if __name__ == "__main__":
    unittest.main()
