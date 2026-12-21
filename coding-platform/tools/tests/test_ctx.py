"""ctx.py tests: no Ollama needed (fake embeddings). Run: python -m unittest discover -s tools/tests"""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ctx  # noqa: E402

CFG = {"roles": {"embed": "fake-embed"}, "ollama_url": "http://127.0.0.1:9"}  # port 9: always refused


def fake_embed_factory(calls=None, dim=64):
    """Deterministic bag-of-words hashing embedder; records every text it was asked to embed."""
    def emb(texts, prefix):
        out = []
        for t in texts:
            if calls is not None:
                calls.append(t)
            v = [0.0] * dim
            for tok in ctx.tokens(t, stop=True):
                v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % dim] += 1.0
            out.append(v)
        return out
    return emb


def write(root, rel, text):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


PY_SRC = '''"""module doc"""
import os


def parse_user_config(path):
    """Read the user configuration file."""
    return open(path).read()


class RateLimiter:
    def acquire(self):
        return True


@decorator
def sendEmailNotification(to, body):
    return None
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        self._home = ctx.AI_HOME
        ctx.AI_HOME = os.path.join(self.tmp, "home")
        os.makedirs(ctx.AI_HOME)

    def tearDown(self):
        ctx.AI_HOME = self._home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def files(self):
        return sorted(os.path.relpath(p, self.repo).replace("\\", "/") for p in ctx.iter_files(self.repo))


class TokenTests(unittest.TestCase):
    def test_splits_snake_and_camel_and_keeps_whole(self):
        t = ctx.tokens("sendEmailNotification parse_user_config")
        for want in ("send", "email", "notification", "sendemailnotification", "parse", "user", "config",
                     "parseuserconfig"):
            self.assertIn(want, t)

    def test_acronym_split(self):
        self.assertIn("http", ctx.tokens("parseHTTPResponse"))
        self.assertIn("response", ctx.tokens("parseHTTPResponse"))

    def test_stopwords_only_removed_when_asked(self):
        self.assertNotIn("the", ctx.tokens("the cat", stop=True))
        self.assertIn("the", ctx.tokens("the cat"))


class ChunkTests(unittest.TestCase):
    def test_python_chunks_follow_functions_and_classes(self):
        cs = ctx.chunk_file("a.py", PY_SRC)
        syms = [c["sym"] for c in cs]
        self.assertIn("parse_user_config", syms)
        self.assertIn("RateLimiter", syms)
        self.assertIn("sendEmailNotification", syms)
        fn = next(c for c in cs if c["sym"] == "sendEmailNotification")
        self.assertTrue(fn["text"].startswith("@decorator"))  # decorator belongs to the chunk
        self.assertNotIn("RateLimiter", fn["text"])

    def test_big_class_splits_per_method(self):
        body = "class Big:\n" + "".join(f"    def m{i}(self):\n" + "        x = 1\n" * 8 for i in range(12))
        syms = [c["sym"] for c in ctx.chunk_file("b.py", body)]
        self.assertIn("Big.m0", syms)
        self.assertIn("Big.m11", syms)

    def test_long_function_is_windowed_and_covers_all_lines(self):
        src = "def long():\n" + "    y = 2\n" * 200
        cs = ctx.chunk_file("c.py", src)
        self.assertGreater(len(cs), 1)
        self.assertEqual(cs[0]["start"], 1)
        self.assertEqual(cs[-1]["end"], 201)
        for a, b in zip(cs, cs[1:]):
            self.assertLessEqual(b["start"], a["end"] + 1)  # no gaps

    def test_markdown_chunks_by_heading(self):
        cs = ctx.chunk_file("d.md", "# Title\nintro line here\n\n## Install\nrun the installer now\n\n## Usage\nuse it often\n")
        self.assertEqual([c["sym"] for c in cs], ["Title", "Install", "Usage"])

    def test_js_function_boundaries(self):
        cs = ctx.chunk_file("e.js", "export function alpha() {\n  return 1\n}\n\nexport async function beta() {\n  return 2\n}\n")
        self.assertEqual([c["sym"] for c in cs], ["alpha", "beta"])

    def test_syntax_error_python_still_chunked(self):
        self.assertTrue(ctx.chunk_file("bad.py", "def (:\n  nonsense here that is long enough\n"))


class IgnoreTests(Base):
    def test_default_ignores(self):
        write(self.repo, "src/app.py", "def f():\n    return 1  # real code here\n")
        write(self.repo, "node_modules/lib/index.js", "function x() { return 1 }\n")
        write(self.repo, "venv/Lib/site.py", "def y():\n    return 2  # venv code\n")
        write(self.repo, "myenv/pyvenv.cfg", "home = x\n")
        write(self.repo, "myenv/mod.py", "def z():\n    return 3  # in a venv dir\n")
        write(self.repo, ".env", "API_KEY=abc\n")
        write(self.repo, "package-lock.json", "{}\n")
        write(self.repo, "yarn.lock", "x\n")
        write(self.repo, "server.pem", "-----BEGIN CERTIFICATE-----\n")
        write(self.repo, "deploy/credentials.json", "{}\n")
        with open(os.path.join(self.repo, "logo.png"), "wb") as f:
            f.write(b"\x89PNG\x00\x00binary")
        self.assertEqual(self.files(), ["src/app.py"])

    def test_gitignore_patterns(self):
        write(self.repo, ".gitignore", "# comment\n*.log\n/build_out/\ngen/\n!keep.log\ndocs/*.tmp\n**/cache/**\n")
        write(self.repo, "a.py", "def a():\n    return 'kept source file'\n")
        write(self.repo, "x.log", "log text\n")
        write(self.repo, "keep.log", "kept log text\n")
        write(self.repo, "build_out/o.py", "def o():\n    return 'ignored anchored dir'\n")
        write(self.repo, "sub/build_out/o.py", "def o2():\n    return 'not anchored here, kept'\n")
        write(self.repo, "gen/g.py", "def g():\n    return 'ignored dir anywhere'\n")
        write(self.repo, "sub/gen/g.py", "def g2():\n    return 'ignored dir nested'\n")
        write(self.repo, "docs/a.tmp", "tmp\n")
        write(self.repo, "docs/b.md", "# doc\nsome documentation text\n")
        write(self.repo, "pkg/cache/c.py", "def c():\n    return 'ignored by double star'\n")
        got = self.files()
        self.assertIn("a.py", got)
        self.assertIn("sub/build_out/o.py", got)
        self.assertIn("docs/b.md", got)
        for bad in ("x.log", "build_out/o.py", "gen/g.py", "sub/gen/g.py", "docs/a.tmp", "pkg/cache/c.py"):
            self.assertNotIn(bad, got)
        self.assertNotIn("keep.log", got)  # .log is not an indexable extension even though negated

    def test_nested_gitignore_applies_only_below_it(self):
        write(self.repo, "sub/.gitignore", "secret_notes.md\n")
        write(self.repo, "sub/secret_notes.md", "# private\nnotes text here\n")
        write(self.repo, "secret_notes.md", "# root\nnotes text here\n")
        got = self.files()
        self.assertNotIn("sub/secret_notes.md", got)

    def test_size_cap(self):
        write(self.repo, "small.py", "def s():\n    return 'small enough'\n")
        write(self.repo, "huge.py", "x = 1\n" * 50)
        old = ctx.MAX_FILE_BYTES
        ctx.MAX_FILE_BYTES = 100
        try:
            self.assertEqual(self.files(), ["small.py"])
        finally:
            ctx.MAX_FILE_BYTES = old

    def test_secret_content_is_never_read(self):
        write(self.repo, "cfg.py", "KEY = 'sk-" + "a" * 40 + "'\n")
        write(self.repo, "ok.py", "def ok():\n    return 'fine code here'\n")
        self.assertIsNone(ctx.read_text(os.path.join(self.repo, "cfg.py")))
        build = ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        idx = ctx.load_index(self.repo)
        self.assertEqual(list(idx.data["files"]), ["ok.py"])
        self.assertEqual(build["files"], 1)

    def test_ai_home_runtime_dirs_skipped_but_not_when_indexing_inside(self):
        home = ctx.AI_HOME
        write(home, "venv-x/a.py", "def a():\n    return 'venv in home'\n")
        write(home, "ollama-models/m.json", "{}\n")
        write(home, "skills/s.md", "# skill\nskill text content\n")
        got = sorted(os.path.relpath(p, home).replace("\\", "/") for p in ctx.iter_files(home))
        self.assertIn("skills/s.md", got)  # indexing AI_HOME itself: only name rules apply
        self.assertNotIn("venv-x/a.py", got)


class IndexTests(Base):
    def setUp(self):
        super().setUp()
        write(self.repo, "app.py", PY_SRC)
        write(self.repo, "notes.md", "# Notes\nHow deployment to production works with the release script.\n")
        write(self.repo, "web/ui.js", "export function renderChart(data) {\n  return data.map(d => d.value)\n}\n")

    def test_keyword_only_index_and_search_when_no_embedder(self):
        st = ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        self.assertEqual(st["chunks_embedded"], 0)
        self.assertEqual(st["chunks_without_vector"], st["chunks"])
        res, note = ctx.search_ex(self.repo, "where do we send email notification", cfg=CFG, refresh=False)
        self.assertEqual(res[0]["file"], "app.py")
        self.assertEqual(res[0]["symbol"], "sendEmailNotification")
        self.assertEqual(res[0]["mode"], "bm25")
        self.assertIn("keyword-only", note)

    def test_search_returns_plain_list_for_legacy_callers(self):
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        res = ctx.search(self.repo, "render chart", cfg=CFG, refresh=False)
        self.assertIsInstance(res, list)
        self.assertEqual(res[0]["file"], "web/ui.js")

    def test_identifier_split_lookup(self):
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        res, _ = ctx.search_ex(self.repo, "render chart", cfg=CFG, refresh=False)
        self.assertEqual(res[0]["file"], "web/ui.js")

    def test_incremental_reindex_by_hash(self):
        calls = []
        emb = fake_embed_factory(calls)
        s1 = ctx.build_index(self.repo, CFG, verbose=False, embedder=emb)
        self.assertEqual(s1["chunks_without_vector"], 0)
        n1 = len(calls)
        self.assertGreater(n1, 0)
        s2 = ctx.build_index(self.repo, CFG, verbose=False, embedder=emb)
        self.assertEqual(len(calls), n1, "nothing changed -> nothing embedded")
        self.assertEqual(s2["files_reused"], 3)
        # touch mtime only: content hash same -> still no embedding
        p = os.path.join(self.repo, "app.py")
        os.utime(p, (1_000_000_000, 1_000_000_000))
        ctx.build_index(self.repo, CFG, verbose=False, embedder=emb)
        self.assertEqual(len(calls), n1)
        # change one function: only that chunk re-embedded
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n\ndef brand_new_helper():\n    return 'added later on'\n")
        s3 = ctx.build_index(self.repo, CFG, verbose=False, embedder=emb)
        self.assertEqual(s3["files_changed"], 1)
        self.assertEqual(len(calls) - n1, 1)
        # deleted file disappears
        os.remove(os.path.join(self.repo, "notes.md"))
        ctx.build_index(self.repo, CFG, verbose=False, embedder=emb)
        self.assertNotIn("notes.md", ctx.load_index(self.repo).data["files"])

    def test_resume_fills_missing_vectors_later(self):
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        s = ctx.build_index(self.repo, CFG, verbose=False, embedder=fake_embed_factory())
        self.assertEqual(s["chunks_without_vector"], 0)
        self.assertGreater(s["chunks_embedded"], 0)

    def test_embedder_failure_keeps_keyword_index(self):
        def boom(texts, prefix):
            raise OSError("ollama died")
        s = ctx.build_index(self.repo, CFG, verbose=False, embedder=boom)
        self.assertEqual(s["chunks_embedded"], 0)
        self.assertEqual(ctx.load_index(self.repo).has_vectors, False)
        res, _ = ctx.search_ex(self.repo, "release script", cfg=CFG, refresh=False)
        self.assertEqual(res[0]["file"], "notes.md")

    def test_model_change_invalidates_vectors(self):
        calls = []
        ctx.build_index(self.repo, CFG, verbose=False, embedder=fake_embed_factory(calls))
        n = len(calls)
        cfg2 = {"roles": {"embed": "other-model"}}
        ctx.build_index(self.repo, cfg2, verbose=False, embedder=fake_embed_factory(calls))
        self.assertEqual(len(calls), 2 * n)


class RetrievalTests(Base):
    def test_rrf_prefers_items_ranked_by_both(self):
        fused = ctx.rrf([["a", "b", "c"], ["d", "b", "e"]])
        order = [i for i, _ in fused]
        self.assertEqual(order[0], "b")           # in both lists beats top of only one
        self.assertEqual(set(order), {"a", "b", "c", "d", "e"})
        self.assertEqual(ctx.rrf([]), [])

    def test_hybrid_uses_both_signals(self):
        # file p is only reachable by embedding-ish overlap, q only by exact keyword; both should surface
        write(self.repo, "p.py", "def alpha():\n    return 'zebra giraffe lion'\n")
        write(self.repo, "q.py", "def uniqueIdentifierXyz():\n    return 1\n")
        write(self.repo, "r.py", "def other():\n    return 'nothing relevant at all'\n")
        ctx.build_index(self.repo, CFG, verbose=False, embedder=fake_embed_factory())
        idx = ctx.load_index(self.repo)
        emb = fake_embed_factory()
        qvec = emb(["zebra uniqueIdentifierXyz"], "")[0]
        r = ctx.retrieve(idx, "zebra uniqueIdentifierXyz", "hybrid", CFG, qvec=qvec)
        self.assertEqual(r["mode"], "hybrid")
        top = [f for f, _, _ in ctx.files_from_hits(idx, r["hits"], 3)]
        self.assertEqual(set(top[:2]), {"p.py", "q.py"})

    def test_exclude_removes_files_from_ranking(self):
        write(self.repo, "p.py", "def findme():\n    return 'findme token'\n")
        write(self.repo, "q.py", "def other():\n    return 'findme token too'\n")
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        idx = ctx.load_index(self.repo)
        r = ctx.retrieve(idx, "findme token", "bm25", CFG, exclude=("p.py",))
        self.assertNotIn("p.py", [idx.chunks[i][0] for i, _ in r["hits"]])

    def test_embedding_failure_at_query_time_falls_back(self):
        write(self.repo, "p.py", "def findme():\n    return 'findme token'\n")
        ctx.build_index(self.repo, CFG, verbose=False, embedder=fake_embed_factory())
        idx = ctx.load_index(self.repo)
        r = ctx.retrieve(idx, "findme", "auto", CFG)   # CFG url is refused -> embed raises -> fallback
        self.assertEqual(r["mode"], "bm25")
        self.assertIn("keyword-only", r["note"])


class ContextTests(Base):
    def setUp(self):
        super().setUp()
        for i in range(30):
            write(self.repo, f"mod{i}.py",
                  f"def handler_{i}(request):\n    \"\"\"Handle request number {i} for billing invoices.\"\"\"\n"
                  + "    total = 0\n" * 25 + "    return total\n")
        write(self.repo, "auth.py", "def verify_password(user, password):\n    \"\"\"Check the login password hash.\"\"\"\n    return True\n")

    def test_budget_is_respected_and_best_chunk_included(self):
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        for budget in (300, 800, 3000):
            text, info = ctx.build_context(self.repo, "fix the login password check", budget, CFG, refresh=False)
            self.assertLessEqual(ctx.est_tokens(text), budget, f"budget {budget}")
            self.assertIn("auth.py", text)
        self.assertIn("verify_password", text)

    def test_keyword_only_fallback_says_so(self):
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        text, info = ctx.build_context(self.repo, "login password", 1500, CFG, refresh=False)
        self.assertEqual(info["mode"], "bm25")
        self.assertIn("keyword-only", text.splitlines()[1])
        self.assertIn("## Repo map", text)
        self.assertIn("## Relevant code", text)

    def test_hybrid_context_has_no_fallback_note(self):
        ctx.build_index(self.repo, CFG, verbose=False, embedder=fake_embed_factory())
        idx = ctx.load_index(self.repo)
        orig = ctx.embed
        ctx.embed = lambda texts, cfg, prefix: fake_embed_factory()(texts, prefix)
        try:
            text, info = ctx.build_context(self.repo, "login password", 1500, CFG, refresh=False)
        finally:
            ctx.embed = orig
        self.assertEqual(info["mode"], "hybrid")
        self.assertNotIn("keyword-only", text)

    def test_map_lists_relevant_files_first(self):
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        text, _ = ctx.build_context(self.repo, "login password", 1500, CFG, refresh=False)
        first_map_line = text.split("## Repo map (relevant files first)\n", 1)[1].splitlines()[0]
        self.assertTrue(first_map_line.startswith("auth.py"))

    def test_cli_context_runs_without_ollama(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        os.environ["OLLAMA_HOST"] = "127.0.0.1:9"
        orig = ctx.load_config
        ctx.load_config = lambda: CFG
        try:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = ctx.main(["context", self.repo, "login", "password", "--budget", "800"])
        finally:
            ctx.load_config = orig
            os.environ.pop("OLLAMA_HOST", None)
        self.assertEqual(rc, 0)
        self.assertIn("keyword-only", out.getvalue())
        self.assertIn("auth.py", out.getvalue())


class EvalTests(Base):
    def test_eval_reports_bm25_hit_rates_without_ollama(self):
        write(self.repo, "billing.py", "def charge_invoice(customer):\n    return 'invoice charged'\n")
        write(self.repo, "auth.py", "def verify_password(user):\n    return True\n")
        ctx.build_index(self.repo, CFG, verbose=False, embedder=None)
        res = ctx.run_eval(self.repo, [("charge an invoice", "billing.py"), ("check password", "auth.py"),
                                       ("unrelated gibberish zzz", "auth.py")], CFG, exclude=(), refresh=False)
        self.assertEqual(res["modes"], ["bm25"])
        self.assertAlmostEqual(res["summary"]["bm25"]["top1"], 2 / 3)
        self.assertIn("bm25", ctx.format_eval(res))
        self.assertGreater(res["tokens"]["whole_repo_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
