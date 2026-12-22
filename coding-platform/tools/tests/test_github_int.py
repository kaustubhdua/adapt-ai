"""GitHub integration: protected-branch refusal, no force-push, PR/checks/issues against a fake GitHub API.
The fake API isolates the network; a real PR workflow needs the owner's GITHUB_TOKEN and is not claimed by these tests."""
import json, os, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import github_int as GH  # noqa: E402

SEEN = []


class FakeGitHub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        out = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        SEEN.append(("GET", self.path, self.headers.get("Authorization")))
        if self.path == "/repos/me/proj":
            return self.reply({"default_branch": "main"})
        if self.path.startswith("/repos/me/proj/actions/runs"):
            return self.reply({"workflow_runs": [{"name": "ci", "head_sha": "abcdef1234", "status": "completed", "conclusion": "success", "html_url": "u"}]})
        if self.path.startswith("/repos/me/proj/issues"):
            return self.reply([{"number": 1, "title": "bug", "state": "open", "html_url": "i1"},
                               {"number": 2, "title": "a PR", "state": "open", "html_url": "p2", "pull_request": {}}])
        self.reply({"message": "nope"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(("POST", self.path, body))
        self.reply({"number": 7, "html_url": "https://github.com/me/proj/pull/7", "state": "open", "draft": body.get("draft")}, 201)


def repo_with_remote(url="https://github.com/me/proj.git"):
    d = tempfile.mkdtemp()
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(g + ["init", "-q"], cwd=d, check=True)
    open(os.path.join(d, "a.txt"), "w").write("x")
    subprocess.run(g + ["add", "-A"], cwd=d, check=True); subprocess.run(g + ["commit", "-qm", "x"], cwd=d, check=True)
    subprocess.run(["git", "remote", "add", "origin", url], cwd=d, check=True)
    return d


class GitHubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitHub)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.old_api = GH.API
        GH.API = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.repo = repo_with_remote()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close(); GH.API = cls.old_api

    def test_owner_repo_from_remote(self):
        self.assertEqual(GH.owner_repo(self.repo), ("me", "proj"))
        self.assertEqual(GH.owner_repo(repo_with_remote("git@github.com:org/thing.git")), ("org", "thing"))
        with self.assertRaises(ValueError):
            GH.owner_repo(repo_with_remote("https://gitlab.com/a/b.git"))

    def test_protected_branches_refused_without_permission(self):
        for b in ("main", "master"):
            with self.assertRaises(PermissionError):
                GH.push(self.repo, b)

    def test_pr_uses_default_branch_and_token(self):
        pr = GH.create_pr(self.repo, "adapt/feature", "Add feature", "body", token="tkn", draft=True)
        self.assertEqual((pr["number"], pr["draft"]), (7, True))
        post = [s for s in SEEN if s[0] == "POST"][-1]
        self.assertEqual(post[2]["base"], "main"); self.assertEqual(post[2]["head"], "adapt/feature")
        self.assertTrue(any(s[2] == "Bearer tkn" for s in SEEN if s[0] == "GET"))

    def test_same_head_and_base_refused(self):
        with self.assertRaises(ValueError):
            GH.create_pr(self.repo, "main", "x", token="tkn", base="main")

    def test_checks_and_issues(self):
        self.assertEqual(GH.checks(self.repo, "abcdef1", token="t")[0]["conclusion"], "success")
        self.assertEqual([i["number"] for i in GH.issues(self.repo, token="t")], [1])   # PRs are not issues

    def test_missing_token_is_a_clear_error_for_writes_reads_go_anonymous(self):
        old = {k: os.environ.pop(k, None) for k in ("GITHUB_TOKEN", "GH_TOKEN")}
        try:
            with self.assertRaises(PermissionError):
                GH.create_pr(self.repo, "feature", "t")
            SEEN.clear()
            self.assertEqual(GH.checks(self.repo, "feature")[0]["conclusion"], "success")
            self.assertTrue(SEEN and all(auth is None for _, _, auth in SEEN))   # no Authorization header sent
        finally:
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
