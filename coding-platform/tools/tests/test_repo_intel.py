"""Repository intelligence on a small mixed Python/JS fixture: symbols, imports, impact, endpoints, tests."""
import os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import repo_intel as RI  # noqa: E402

FILES = {
    "app/models.py": "class User:\n    pass\n\n\ndef make_user(name):\n    return User()\n",
    "app/api.py": "from fastapi import APIRouter\nfrom .models import make_user\nrouter = APIRouter()\n\n\n@router.post('/users')\ndef create(name: str):\n    return make_user(name)\n\n\n@router.get('/health')\ndef health():\n    return 'ok'\n",
    "app/__init__.py": "",
    "tests/test_api.py": "from app.api import create\n\n\ndef test_create():\n    assert create('a') is not None\n",
    "web/src/api.js": "export async function getUsers() { return fetch('/users') }\nexport const helper = (x) => x\n",
    "web/src/App.jsx": "import { getUsers } from './api'\nexport default function App() { getUsers(); return null }\n",
    "web/server.js": "const express = require('express')\nconst app = express()\napp.get('/status', (q, r) => r.send('ok'))\n",
    "web/src/api.test.js": "import { getUsers } from './api'\ntest('loads users', () => {})\n",
}


class Intel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = tempfile.mkdtemp()
        for rel, text in FILES.items():
            p = os.path.join(cls.repo, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", newline="\n") as f:
                f.write(text)
        cls.intel = RI.build(cls.repo)

    def test_python_symbols_and_references(self):
        r = RI.find(self.intel, "make_user")
        self.assertEqual([(d["file"], d["kind"]) for d in r["definitions"]], [("app/models.py", "function")])
        self.assertIn("app/api.py", r["referenced_in"])

    def test_js_symbols(self):
        self.assertEqual(RI.find(self.intel, "getUsers")["definitions"][0]["file"], "web/src/api.js")
        self.assertEqual(RI.find(self.intel, "helper")["definitions"][0]["kind"], "function")

    def test_dependency_graph_and_impact(self):
        self.assertIn("app/models.py", self.intel["deps"]["app/api.py"])
        self.assertIn("web/src/api.js", self.intel["deps"]["web/src/App.jsx"])
        imp = RI.impact(self.intel, ["app/models.py"])
        self.assertEqual(imp["affected"], ["app/api.py", "tests/test_api.py"])
        self.assertEqual(imp["tests"], ["tests/test_api.py"])
        self.assertIn("web/src/api.test.js", RI.impact(self.intel, ["web/src/api.js"])["tests"])

    def test_endpoints(self):
        eps = {(e["method"], e["path"]) for e in RI.endpoints(self.intel)}
        self.assertEqual(eps, {("POST", "/users"), ("GET", "/health"), ("GET", "/status")})

    def test_tests_discovered(self):
        found = {t["file"]: t["tests"] for t in RI.tests(self.intel)}
        self.assertEqual(found, {"tests/test_api.py": ["test_create"], "web/src/api.test.js": ["loads users"]})

    def test_hotspots_from_git(self):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(g + ["init", "-q"], cwd=self.repo, check=True)
        subprocess.run(g + ["add", "-A"], cwd=self.repo, check=True)
        subprocess.run(g + ["commit", "-qm", "x"], cwd=self.repo, check=True)
        self.assertIn("app/api.py", [h["file"] for h in RI.hotspots(self.repo)])


if __name__ == "__main__":
    unittest.main()
