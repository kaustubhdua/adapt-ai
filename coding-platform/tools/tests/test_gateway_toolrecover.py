"""recover_tool_calls: a tool call printed as text by a small local model becomes a structured tool_call."""
import json, os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gateway as G  # noqa: E402
import tempfile as _tf  # noqa: E402
G.LOG = __import__('os').path.join(_tf.mkdtemp(), 'gateway.log')   # keep test traffic out of the real log

TOOLS = [{"type": "function", "function": {"name": "write_file", "parameters": {}}},
         {"type": "function", "function": {"name": "read_file", "parameters": {}}}]


def chat(content, **msg):
    return {"choices": [{"index": 0, "message": dict({"role": "assistant", "content": content}, **msg), "finish_reason": "stop"}]}


def calls(c):
    m = c["choices"][0]["message"]
    return [(t["function"]["name"], json.loads(t["function"]["arguments"])) for t in m.get("tool_calls") or []]


class Recover(unittest.TestCase):
    def test_bare_json_seen_from_qwen_7b(self):   # the exact shape Ollama returned on 2026-12-16
        c = chat('{"name": "write_file", "arguments": {"path": "calc.py", "content": "def add(a, b):\\n    return a + b"}}')
        self.assertTrue(G.recover_tool_calls(c, TOOLS))
        self.assertEqual(calls(c), [("write_file", {"path": "calc.py", "content": "def add(a, b):\n    return a + b"})])
        self.assertEqual(c["choices"][0]["finish_reason"], "tool_calls")
        self.assertIsNone(c["choices"][0]["message"]["content"])

    def test_tool_call_tags_and_prose_kept(self):
        c = chat('I will read it.\n<tool_call>\n{"name": "read_file", "arguments": {"path": "a.py"}}\n</tool_call>')
        self.assertTrue(G.recover_tool_calls(c, TOOLS))
        self.assertEqual(calls(c), [("read_file", {"path": "a.py"})])
        self.assertEqual(c["choices"][0]["message"]["content"], "I will read it.")

    def test_fenced_json_and_string_arguments(self):
        c = chat('```json\n{"name": "read_file", "arguments": "{\\"path\\": \\"b.py\\"}"}\n```')
        self.assertTrue(G.recover_tool_calls(c, TOOLS))
        self.assertEqual(calls(c), [("read_file", {"path": "b.py"})])

    def test_list_of_calls(self):
        c = chat('[{"name": "read_file", "arguments": {"path": "a"}}, {"name": "read_file", "parameters": {"path": "b"}}]')
        self.assertTrue(G.recover_tool_calls(c, TOOLS))
        self.assertEqual([a["path"] for _, a in calls(c)], ["a", "b"])

    def test_leaves_normal_answers_alone(self):
        for text in ("Here is the fix: change - to +.", '{"answer": 42}', '{"name": "delete_everything", "arguments": {}}',
                     '```json\n{"name": "write_file"\n```'):
            c = chat(text)
            self.assertFalse(G.recover_tool_calls(c, TOOLS), text)
            self.assertEqual(c["choices"][0]["message"]["content"], text)

    def test_no_tools_offered_or_real_tool_calls_present(self):
        self.assertFalse(G.recover_tool_calls(chat('{"name": "write_file", "arguments": {}}'), []))
        c = chat(None, tool_calls=[{"id": "x", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}])
        self.assertFalse(G.recover_tool_calls(c, TOOLS))


if __name__ == "__main__":
    unittest.main()
