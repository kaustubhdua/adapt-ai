import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "train"))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import distill


class DistillTests(unittest.TestCase):
    def test_blocks(self):
        r = "```python\ndef f():\n    return 1\n```\n```python\nassert f() == 1\n```"
        self.assertEqual(len(distill.blocks(r)), 2)

    def test_passing_and_failing_tests(self):
        os.makedirs(os.path.join(distill.AI_HOME, "tmp"), exist_ok=True)
        self.assertTrue(distill.run_tests("def f():\n    return 1", "assert f() == 1")[0])
        self.assertFalse(distill.run_tests("def f():\n    return 2", "assert f() == 1")[0])

    def test_denylist_blocks_unsafe_code(self):
        ok, note = distill.run_tests("import subprocess\ndef f(): pass", "assert True")
        self.assertFalse(ok)
        self.assertIn("denylist", note)

    def test_overlap_filter(self):
        bench = [distill.words("Write a function top_words that returns the most frequent words in a text")]
        self.assertTrue(distill.too_close("Write a function top_words returning the most frequent words in a text", bench))
        self.assertFalse(distill.too_close("Write a function that merges overlapping intervals", bench))

    def test_gate_refuses_unlisted_and_unchecked(self):
        with self.assertRaises(SystemExit):
            distill.load_teacher("nobody:nothing")
        with self.assertRaises(SystemExit):
            distill.load_teacher("groq:openai/gpt-oss-120b")   # provider_terms_checked is false by default


if __name__ == "__main__":
    unittest.main()
