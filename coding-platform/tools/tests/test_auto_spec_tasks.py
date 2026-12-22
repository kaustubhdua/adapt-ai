"""Building from a spec: a README named as the specification is not a docs task; caches are not repo files."""
import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_HOME", r"D:\kd ai\ai")
import auto  # noqa: E402

BUILD = ("Implement the smart waste management library described in README.md. Fill in smartwaste/bins.py, "
         "smartwaste/alerts.py, smartwaste/routes.py and smartwaste/api.py so that the tests in tests/ pass.")


class SpecTasks(unittest.TestCase):
    def test_build_from_readme_is_a_feature(self):
        self.assertEqual(auto.classify(BUILD)["task_type"], "feature")
        self.assertEqual(auto.classify("Build the CLI as specified in the README")["task_type"], "feature")

    def test_real_docs_tasks_stay_docs(self):
        self.assertEqual(auto.classify("Write a README for this project")["task_type"], "docs")
        self.assertEqual(auto.classify("Add docstrings to utils.py")["task_type"], "docs")

    def test_several_named_source_files_is_multi_file(self):
        self.assertTrue(auto.MULTI_FILE_RX.search(BUILD))
        self.assertFalse(auto.MULTI_FILE_RX.search("Fix the bug in calc.py"))

    def test_caches_are_not_repo_files(self):
        d = tempfile.mkdtemp()
        for sub in (".pytest_cache", ".mypy_cache", "pkg"):
            os.makedirs(os.path.join(d, sub))
            open(os.path.join(d, sub, "README.md"), "w").close()
        self.assertEqual(auto.repo_files(d), ["pkg/README.md"])


if __name__ == "__main__":
    unittest.main()
