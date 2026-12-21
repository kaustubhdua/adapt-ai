import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import agent


class ProjectToolPathTests(unittest.TestCase):
    def test_repo_local_venv_and_node_bins_are_available(self):
        with tempfile.TemporaryDirectory() as repo:
            expected = [
                os.path.join(repo, ".venv", "Scripts"),
                os.path.join(repo, "node_modules", ".bin"),
            ]
            for path in expected:
                os.makedirs(path)
            self.assertEqual(agent.project_tool_paths(repo), expected)

    def test_absent_repo_toolchains_do_not_add_paths(self):
        with tempfile.TemporaryDirectory() as repo:
            self.assertEqual(agent.project_tool_paths(repo), [])


if __name__ == "__main__":
    unittest.main()
