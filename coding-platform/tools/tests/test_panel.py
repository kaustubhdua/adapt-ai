"""Panel logic with fake models: no Ollama, no network."""
import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import panel  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def fake(replies, clock=None, step=10):
    """replies: member id -> function(system, user) -> text. Every call advances the fake clock by `step` seconds."""
    calls = []

    def call(m, msgs):
        calls.append((m["id"], msgs[0]["content"][:20]))
        if clock:
            clock.t += step
        r = replies[m["id"]]
        return r(msgs[0]["content"], msgs[1]["content"]) if callable(r) else r
    return call, calls


M = [{"id": "big", "model": "qwen2.5-coder:7b", "strength": 3},
     {"id": "other", "model": "llama3.2:1b", "strength": 1},
     {"id": "small", "model": "qwen2.5-coder:1.5b", "strength": 2}]


def by_stage(text_for):
    """A member whose reply depends on which step asked (SOLVE / GROUP / DEBATE / DOUBT / COMBINE)."""
    def r(system, user):
        for key, out in text_for.items():
            if system.startswith(key):
                return out
        return "ANSWER: ?"
    return r


class Basics(unittest.TestCase):
    def test_family_and_short_answer(self):
        self.assertEqual(panel.family("qwen2.5-coder:7b"), "qwen")
        self.assertEqual(panel.family("groq / gpt-oss-120b"), "gpt-oss")
        self.assertEqual(panel.family("llama3.2:1b"), "llama")
        self.assertEqual(panel.short_answer("intro\n**ANSWER:** 42\nwhy"), "42")
        self.assertEqual(panel.short_answer("just text"), "just text")

    def test_same_family_counts_once(self):
        rows = [{"label": "A", "family": "qwen", "answer": "ANSWER: 1"},
                {"label": "B", "family": "qwen", "answer": "ANSWER: 1"},
                {"label": "C", "family": "llama", "answer": "ANSWER: 2"}]
        share, best, nf = panel.agreement(rows)
        self.assertEqual((share, nf), (0.5, 2))     # two qwen sizes agreeing are one view, not a 2-1 majority

    def test_same_claim_rules(self):
        self.assertTrue(panel.same_claim("ANSWER: -2", "**ANSWER:** -2\nfloor"))
        self.assertFalse(panel.same_claim("ANSWER: -2", "ANSWER: 1"))
        self.assertFalse(panel.same_claim("ANSWER: 2", "ANSWER: -2"))          # '-2' does not contain the claim '2'
        self.assertTrue(panel.same_claim("ANSWER: [3, 4]", "ANSWER: it prints [3, 4]"))
        self.assertFalse(panel.same_claim("ANSWER: -2", "The expression evaluates to 1, because ..."))
        self.assertTrue(panel.same_claim("ANSWER: -2", "It prints -2 since // floors."))
        self.assertIsNone(panel.same_claim("long free text one", "long free text two"))
        # seen in the benchmark: '2' was counted as agreeing with '2.5'
        self.assertFalse(panel.same_claim("ANSWER: 2", "The code will print 2.5, rounded to one decimal place."))
        self.assertFalse(panel.same_claim("ANSWER: 2", "ANSWER: 2.5"))
        self.assertTrue(panel.same_claim("ANSWER: 2", "It prints 2."))

    def test_lead_grouping_cannot_hide_a_clear_mismatch(self):
        # seen for real: the lead model put '-2' and 'evaluates to 1' in one group and reported full agreement
        rows = [{"label": "A", "family": "qwen", "answer": "ANSWER: -2\nfloor division"},
                {"label": "B", "family": "llama", "answer": "The expression evaluates to 1, because 3 / -2 ..."}]
        share, best, nf = panel.agreement(rows, groups=[["A", "B"]])
        self.assertEqual((share, nf), (0.5, 2))
        self.assertEqual(panel.confidence(share, nf, None)[0], "low")
        rows[1]["answer"] = "ANSWER: -2\nyes"
        self.assertEqual(panel.agreement(rows, groups=[["A", "B"]])[0], 1.0)

    def test_unclear_member_is_named_not_called_a_disagreement(self):
        level, why = panel.confidence(0.5, 2, None, unclear=1)
        self.assertEqual(level, "low")
        self.assertIn("did not give a clear answer", why)

    def test_confidence_rules(self):
        self.assertEqual(panel.confidence(1.0, 1, True)[0], "low")
        self.assertEqual(panel.confidence(1.0, 2, True)[0], "high")
        self.assertEqual(panel.confidence(1.0, 2, False)[0], "medium")
        self.assertEqual(panel.confidence(0.67, 3, None)[0], "medium")
        self.assertEqual(panel.confidence(0.5, 2, None)[0], "low")


class Flow(unittest.TestCase):
    def test_agreement_runs_a_challenge_and_is_high(self):
        big = by_stage({panel.SOLVE[:10]: "ANSWER: 1\n3 // 2 is floor division.",
                        panel.GROUP[:10]: '{"groups": [["A","B"]], "disagreements": [], "critical": false}',
                        panel.DOUBT[:10]: "Weak: // on ints always floors.\nVERDICT: holds",
                        panel.COMBINE[:10]: "ANSWER: 1\nFloor division."})
        call, calls = fake({"big": big, "other": "ANSWER: 1\nfloor"})
        ev = []
        r = panel.run("what is 3 // 2?", M[:2], call, ev.append)
        self.assertEqual((r["confidence"], r["agreement"], r["rounds"], r["short"]), ("high", 1.0, 1, "1"))
        self.assertTrue(r["doubt"]["holds"])
        self.assertIn("doubt", [e["stage"] for e in ev])
        self.assertNotIn("debate", [e["stage"] for e in ev])

    def test_disagreement_triggers_a_debate_round(self):
        big = by_stage({panel.SOLVE[:10]: "ANSWER: 1", panel.DEBATE[:10]: "ANSWER: 1\nchecked",
                        panel.GROUP[:10]: '{"groups": [["A"],["B"]], "disagreements": ["1 vs 1.5"], "critical": true}',
                        panel.COMBINE[:10]: "ANSWER: 1\nleading answer 1; [B] said 1.5"})
        other = by_stage({panel.SOLVE[:10]: "ANSWER: 1.5", panel.DEBATE[:10]: "ANSWER: 1.5\nstill think so"})
        call, _ = fake({"big": big, "other": other})
        ev = []
        r = panel.run("q", M[:2], call, ev.append)
        stages = [e["stage"] for e in ev]
        self.assertIn("debate", stages)
        self.assertEqual(stages.count("revised"), 2)
        self.assertEqual((r["rounds"], r["confidence"]), (2, "low"))
        self.assertEqual(r["disagreements"], ["1 vs 1.5"])
        self.assertIn("disagree", r["why"])
        self.assertNotIn("[B]", r["answer"])

    def test_failed_member_is_dropped_not_counted(self):
        def boom(s, u):
            raise RuntimeError("model not loaded")
        call, _ = fake({"big": "ANSWER: 7", "other": boom})
        ev = []
        r = panel.run("q", M[:2], call, ev.append)
        self.assertEqual(r["families"], 1)
        self.assertEqual(r["confidence"], "low")              # one family left: said plainly, never 'agreement'
        self.assertIn("failed", [e["stage"] for e in ev])

    def test_no_member_answers(self):
        def boom(s, u):
            raise RuntimeError("down")
        call, _ = fake({"big": boom, "other": boom})
        self.assertFalse(panel.run("q", M[:2], call)["ok"])

    def test_budget_skips_extra_members_and_rounds(self):
        clock = Clock()
        call, calls = fake({"big": "ANSWER: 1", "other": "ANSWER: 2", "small": "ANSWER: 3"}, clock, step=100)
        ev = []
        r = panel.run("q", M, call, ev.append, budget_s=150, clock=clock)
        self.assertIn("skip", [e["stage"] for e in ev])
        self.assertLessEqual(r["seconds"], 300)
        self.assertNotIn("debate", [e["stage"] for e in ev])

    def test_context_reaches_the_members(self):
        seen = []
        call, _ = fake({"big": lambda s, u: seen.append(u) or "ANSWER: x", "other": "ANSWER: x"})
        panel.run("q", M[:2], call, context="def f(): pass")
        self.assertIn("def f(): pass", seen[0])


if __name__ == "__main__":
    unittest.main()
