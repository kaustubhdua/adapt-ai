import json, os, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import skills


class SkillTests(unittest.TestCase):
    def test_frontmatter_folded_and_plain(self):
        meta, body = skills.parse_frontmatter("---\nname: x\ndescription: >-\n  one two\n  three\n---\n# Body\nhi")
        self.assertEqual(meta["name"], "x")
        self.assertEqual(meta["description"], "one two three")
        self.assertTrue(body.startswith("# Body"))

    def test_discover_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "skills", "pack", "alpha"))
            open(os.path.join(d, "skills", "pack", "alpha", "SKILL.md"), "w", encoding="utf-8").write("---\nname: alpha\ndescription: does a\n---\nDo A.")
            old = skills.search_roots
            skills.search_roots = lambda: [os.path.join(d, "skills")]
            try:
                self.assertEqual([s["name"] for s in skills.discover()], ["alpha"])
                p = skills.load("alpha")
                self.assertIn("Do A.", p)
                self.assertIn("Never invent", p)
                with self.assertRaises(KeyError):
                    skills.load("missing")
            finally:
                skills.search_roots = old

    def test_long_skill_is_cut(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "s"))
            open(os.path.join(d, "s", "SKILL.md"), "w", encoding="utf-8").write("---\nname: big\n---\n" + "x" * 30000)
            old = skills.search_roots
            skills.search_roots = lambda: [d]
            try:
                self.assertIn("cut to fit", skills.load("big"))
            finally:
                skills.search_roots = old


def _mk(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8").write(text)


def fake_tree(root):
    """two plugins; one duplicate copy of plugin 'devpack'; one skill with scripts + references."""
    for copy in ("a1", "b2"):
        pr = os.path.join(root, copy, "plugin_x")
        _mk(os.path.join(pr, ".claude-plugin", "plugin.json"), json.dumps({"name": "devpack"}))
        _mk(os.path.join(pr, "skills", "debugging-bugs", "SKILL.md"),
            "---\nname: debugging-bugs\ndescription: Use when debugging a bug, crash or failing test in code\n---\n# Debugging\nFind root cause.")
        _mk(os.path.join(pr, "skills", "debugging-bugs", "references", "tips.md"), "tip text")
        _mk(os.path.join(pr, "skills", "debugging-bugs", "scripts", "run.py"), "print('never copied')")
        _mk(os.path.join(pr, "skills", "debugging-bugs", "tool.exe"), "MZ")
    pr = os.path.join(root, "a1", "plugin_y")
    _mk(os.path.join(pr, ".claude-plugin", "plugin.json"), json.dumps({"name": "fin"}))
    _mk(os.path.join(pr, "skills", "variance", "SKILL.md"), "---\nname: variance\ndescription: Quarterly budget variance analysis for finance teams\n---\nbody")
    _mk(os.path.join(pr, "skills", "variance-copy", "SKILL.md"), "---\nname: variance-copy\ndescription: Quarterly budget variance analysis for finance teams\n---\nbody")


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src, self.dest = os.path.join(self.tmp.name, "src"), os.path.join(self.tmp.name, "imported")
        fake_tree(self.src)
        self.old = skills.imported_dir, skills.search_roots
        skills.imported_dir = lambda: self.dest
        skills.search_roots = lambda: [os.path.join(self.tmp.name, "none")]

    def tearDown(self):
        skills.imported_dir, skills.search_roots = self.old
        self.tmp.cleanup()

    def test_import_copies_text_only_and_dedupes(self):
        idx = skills.import_skills(self.src, self.dest)
        ids = [s["id"] for s in idx["skills"]]
        self.assertEqual(ids, ["devpack:debugging-bugs", "fin:variance"])      # 2nd devpack copy + variance-copy skipped
        self.assertEqual(len(idx["duplicates_skipped"]), 2)
        d = os.path.join(self.dest, "devpack", "debugging-bugs")
        self.assertTrue(os.path.isfile(os.path.join(d, "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(d, "references", "tips.md")))
        self.assertFalse(os.path.exists(os.path.join(d, "scripts")))
        self.assertFalse(os.path.exists(os.path.join(d, "tool.exe")))
        e = idx["skills"][0]
        self.assertEqual(sorted(e["scripts"]), ["scripts/run.py", "tool.exe"])
        self.assertEqual(e["scripts_note"], "has scripts (not executed)")
        self.assertEqual(len(e["sha256"]), 64)
        self.assertTrue(e["source"].endswith("debugging-bugs"))

    def test_import_is_idempotent(self):
        skills.import_skills(self.src, self.dest)
        p = os.path.join(self.dest, "index.json")
        first, mt = open(p, "rb").read(), os.path.getmtime(os.path.join(self.dest, "devpack", "debugging-bugs", "SKILL.md"))
        skills.import_skills(self.src, self.dest)
        self.assertEqual(open(p, "rb").read(), first)
        self.assertEqual(os.path.getmtime(os.path.join(self.dest, "devpack", "debugging-bugs", "SKILL.md")), mt)

    def test_summary_list_resolve_load(self):
        sm = skills.import_summary(skills.import_skills(self.src, self.dest))
        self.assertEqual((sm["total"], sm["plugins"], sm["coding_relevant"]), (2, 2, 1))
        self.assertEqual([s["id"] for s in skills.list_skills(category="debugging")], ["devpack:debugging-bugs"])
        self.assertEqual([s["id"] for s in skills.list_skills(search="budget variance")], ["fin:variance"])
        self.assertEqual(skills.resolve("debugging-bugs")["id"], "devpack:debugging-bugs")
        self.assertEqual(skills.resolve("devpack/debugging-bugs")["id"], "devpack:debugging-bugs")
        self.assertIn("Find root cause.", skills.load("devpack:debugging-bugs"))   # what ai.ps1 task -Skill uses
        with self.assertRaises(KeyError):
            skills.load("nope:none")

    def test_suggest_top3(self):
        skills.import_skills(self.src, self.dest)
        top = skills.suggest("my python test is failing with a crash, need to debug it")
        self.assertEqual(top[0]["id"], "devpack:debugging-bugs")
        self.assertLessEqual(len(top), 3)
        self.assertEqual(skills.suggest("zzzz qqqq"), [])


class CategoriseTrimTests(unittest.TestCase):
    def test_categorise(self):
        self.assertEqual(skills.categorise("systematic-debugging", "Use when a bug or test failure appears", "superpowers")[:2], ("debugging", True))
        self.assertEqual(skills.categorise("test-driven-development", "write the test first, unit tests", "superpowers")[:2], ("testing", True))
        self.assertEqual(skills.categorise("review-migration", "review a database migration for safety", "backend-design")[0], "backend")
        c, rel, dom = skills.categorise("close-month", "month end close and journal entries", "finance")
        self.assertEqual((c, rel, dom), ("other", False, "finance"))
        c, rel, _ = skills.categorise("landing-page", "polished marketing-style pages", "")
        self.assertFalse(rel)

    def test_trim_keeps_head_and_core_rules(self):
        filler = "\n".join("filler line number %d with some words" % i for i in range(400))
        text = ("---\nname: big\ndescription: a big skill\n---\nIntro paragraph.\n\n## Background\n" + filler +
                "\n\n## Rules\nYou must never skip step one.\n\n## Appendix\n" + filler)
        out, info = skills.trim_skill(text, 600)
        self.assertTrue(info["trimmed"])
        self.assertIn("name: big", out)
        self.assertIn("Intro paragraph.", out)
        self.assertIn("never skip step one", out)
        self.assertLessEqual(skills.est_tokens(out), 600 + 50)
        self.assertIn("Sections left out", out)
        small, i2 = skills.trim_skill("---\nname: s\n---\nshort", 600)
        self.assertFalse(i2["trimmed"])

    def test_headings_in_code_fences_ignored(self):
        secs = skills._sections("# A\ntext\n```\n# not a heading\n```\n# B\nmore")
        self.assertEqual([h for h, _ in secs], ["A", "B"])


class EndpointTests(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.tmp = tempfile.TemporaryDirectory()
        self.src, self.dest = os.path.join(self.tmp.name, "src"), os.path.join(self.tmp.name, "imported")
        fake_tree(self.src)
        self.old = skills.imported_dir, skills.search_roots
        skills.imported_dir = lambda: self.dest
        skills.search_roots = lambda: [os.path.join(self.tmp.name, "none")]
        skills.import_skills(self.src, self.dest)
        import taskstore, tempfile as _tf
        self.old_store = server._STORE["s"]
        server._STORE["s"] = taskstore.Store(os.path.join(_tf.mkdtemp(), "tasks.db"))   # keep audit rows out of the real store
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        self.old_port = server.PORT
        server.PORT = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.PORT = self.old_port
        self.server._STORE["s"] = self.old_store
        skills.imported_dir, skills.search_roots = self.old
        self.tmp.cleanup()

    def get(self, path, token=True, host=None):
        h = {"Host": host or f"127.0.0.1:{self.server.PORT}"}
        if token:
            h["X-AI-Token"] = self.server.TOKEN
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.PORT}{path}", headers=h)
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            r = op.open(req, timeout=10)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_skills_list_and_filters(self):
        st, rows = self.get("/api/skills")
        self.assertEqual(st, 200)
        self.assertEqual({r["id"] for r in rows}, {"devpack:debugging-bugs", "fin:variance"})
        self.assertEqual(set(rows[0]), {"id", "name", "description", "category", "plugin", "coding_relevant"})
        self.assertEqual([r["id"] for r in self.get("/api/skills?category=debugging")[1]], ["devpack:debugging-bugs"])
        self.assertEqual([r["id"] for r in self.get("/api/skills?q=budget")[1]], ["fin:variance"])

    def test_skill_detail(self):
        st, d = self.get("/api/skills/devpack:debugging-bugs")
        self.assertEqual(st, 200)
        self.assertIn("Find root cause.", d["text"])
        self.assertIn("Find root cause.", d["prompt"])
        self.assertEqual(d["scripts_note"], "has scripts (not executed)")
        self.assertEqual(self.get("/api/skills/devpack%3Adebugging-bugs")[0], 200)
        self.assertEqual(self.get("/api/skills/nope:nope")[0], 404)

    def test_agents(self):
        st, body = self.get("/api/agents")
        self.assertEqual(st, 200)
        rows = body["agents"]
        self.assertTrue(rows)
        for k in ("id", "name", "version", "level", "integration", "evidence", "why_not_higher", "style"):
            self.assertIn(k, rows[0])
        self.assertIn("aider", [r["id"] for r in rows])
        self.assertEqual(body["levels"][-1], "tested")

    def test_guards_still_apply(self):
        self.assertEqual(self.get("/api/skills", token=False)[0], 401)
        self.assertEqual(self.get("/api/skills", host="evil.example:80")[0], 403)
        self.assertEqual(self.get("/api/agents", token=False)[0], 401)


DBG = ["superpowers:systematic-debugging", "mattpocock-skills:diagnosing-bugs", "engineering:debug",
       "zizi-skills:debugging-and-error-recovery", "backend-design:debugging-discipline"]
TDD = ["superpowers:test-driven-development", "mattpocock-skills:tdd", "zizi-skills:tdd-skill"]
TESTS = TDD + ["engineering:testing-strategy", "backend-design:testing-with-discernment", "agentic-council:testing-strategy"]
REVIEW = ["engineering:code-review", "mattpocock-skills:code-review", "superpowers:requesting-code-review",
          "zizi-skills:adversarial-review", "senior-engineering-partner:senior-engineering-partner"]
SECURITY = ["claude-security:attack-surface-analysis", "claude-security:claude-security", "backend-design:security-discipline", "zizi-skills:security-and-hardening", "backend-design:auth-and-authorization"]
DESIGN = ["frontend-design:frontend-design", "impeccable:impeccable", "taste-skill:design-taste-frontend", "website-design:landing-page"]
# 30 labelled prompts: (task, acceptable skill ids). Hand-written from what a coding session would ask; labels by skill meaning.
SUGGEST_CASES = [
    ("debug a failing test", DBG), ("fix a bug where the app crashes on startup", DBG),
    ("find the root cause of an intermittent error", DBG),
    ("write tests first before implementing a feature", TDD), ("add unit tests for this module", TESTS),
    ("plan a testing strategy for the project", TESTS),
    ("review my code changes before merging", REVIEW),
    ("I received review comments and need to address them", ["superpowers:receiving-code-review"]),
    ("write an implementation plan for a multi-step feature", ["superpowers:writing-plans", "zizi-skills:planning", "mattpocock-skills:to-spec", "mattpocock-skills:to-tickets"]),
    ("brainstorm and design a new feature before coding", ["superpowers:brainstorming", "mattpocock-skills:grilling", "mattpocock-skills:grill-me", "zizi-skills:idea-refine"]),
    ("execute an existing plan step by step", ["superpowers:executing-plans", "superpowers:subagent-driven-development"]),
    ("design a database schema", ["agentic-council:schema-design", "backend-design:data-modeling-discipline", "agentic-council:architect-schema-design"]),
    ("safe database migration adding a column", ["backend-design:migration-safety", "coding-skills:expand-contract", "zizi-skills:deprecation-and-migration"]),
    ("slow SQL query needs optimization", ["coding-skills:query-plans", "coding-skills:index-design", "backend-design:query-discipline", "zizi-skills:database-optimization"]),
    ("design a REST API", ["agentic-council:api-design", "agentic-council:architect-api-design", "backend-design:think-before-coding"]),
    ("authentication and authorization for my endpoint", SECURITY),
    ("security review of my code for vulnerabilities", SECURITY),
    ("build a landing page for my startup", DESIGN),
    ("make this React component look polished and not generic", DESIGN + ["emil:emil-design-eng"]),
    ("add smooth animation to a modal", ["emil:animate", "emil:emil-design-eng", "emil:review-animations", "emil:improve-animations"]),
    ("audit accessibility of my UI", ["design-skills:accessibility-audit", "impeccable:audit", "agentic-council:a11y-audit", "design:accessibility-review"]),
    ("deploy checklist before releasing to production", ["engineering:deploy-checklist", "agentic-council:deployment-plan"]),
    ("production is down, handle the incident", ["engineering:incident-response"]),
    ("write documentation for this codebase", ["engineering:documentation", "agentic-council:documentation-plan"]),
    ("refactor to reduce complexity and coupling", ["coding-skills:connascence", "coding-skills:cyclomatic-complexity", "coding-skills:module-depth",
                                                    "mattpocock-skills:codebase-design", "engineering:tech-debt", "mattpocock-skills:improve-codebase-architecture"]),
    ("system architecture decision for a new service", ["engineering:architecture", "engineering:system-design", "zizi-skills:service-architecture"]),
    ("resolve git merge conflicts", ["mattpocock-skills:resolving-merge-conflicts"]),
    ("idempotent retry for a payment webhook", ["backend-design:idempotency-and-side-effects", "coding-skills:retry-amplification"]),
    ("improve performance and latency of my service", ["backend-design:performance-and-scaling", "coding-skills:tail-latency", "agentic-council:performance-audit"]),
    ("floating point rounding bug with money amounts", ["coding-skills:floating-point"]),
]


def suggest_rates(fn=None):
    """-> (top1, top3, misses) over SUGGEST_CASES using the real imported catalogue."""
    fn = fn or skills.suggest
    t1 = t3 = 0
    miss = []
    for task, ok in SUGGEST_CASES:
        ids = [s["id"] for s in fn(task, 3)]
        t1 += bool(ids and ids[0] in ok)
        hit = any(i in ok for i in ids)
        t3 += hit
        if not hit:
            miss.append((task, ids))
    return t1 / len(SUGGEST_CASES), t3 / len(SUGGEST_CASES), miss


class SuggestQualityTests(unittest.TestCase):
    def test_domain_penalty_and_priority_with_fake_items(self):
        def it(i, plugin, desc, rel=True):
            return {"id": i, "name": i.split(":")[1], "description": desc, "plugin": plugin, "category": "debugging",
                    "coding_relevant": rel, "imported": True}
        items = [it("aws-data-analytics:debug-job", "aws-data-analytics", "debug a failing job"),
                 it("superpowers:systematic-debugging", "superpowers", "debug a failing test or bug")]
        self.assertEqual(skills.suggest("debug a failing test", items=items)[0]["id"], "superpowers:systematic-debugging")
        self.assertEqual(skills.suggest("debug a failing aws job", items=items)[0]["id"], "aws-data-analytics:debug-job")

    def test_synonyms_and_stemming(self):
        items = [{"id": "p:diagnosing-bugs", "name": "diagnosing-bugs", "description": "find the cause", "plugin": "p",
                  "category": "debugging", "coding_relevant": True, "imported": True}]
        self.assertTrue(skills.suggest("my app crashes", items=items))
        self.assertTrue(skills.suggest("execute the plan", items=[dict(items[0], id="p:executing-plans", name="executing-plans")]))

    def test_labelled_hit_rates_on_real_catalogue(self):
        if len(skills.load_index()) < 500:
            self.skipTest("real skills not imported")
        t1, t3, miss = suggest_rates()
        self.assertGreaterEqual(t1, 0.75, miss)
        self.assertGreaterEqual(t3, 0.9, miss)


if __name__ == "__main__":
    unittest.main()
