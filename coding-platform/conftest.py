# The coding platform's own tests are Windows-oriented (Ollama, AI_HOME, local agents) and are run separately:
#   python -m unittest discover -s coding-platform/tools/tests
# Keep them out of the repository-wide `pytest` run in CI.
collect_ignore_glob = ["*"]
