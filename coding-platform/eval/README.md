# Private benchmark

`run_eval.py` imports a `tasks.py` placed next to it. The real task file (18 small coding tasks with hidden checks) is kept out
of this repository on purpose: published tasks end up in model training data and stop being a fair test.

To use the runner, write your own `tasks.py` with a list `T` of dicts made by a `task(**kw)` helper. Each task has `id`, `kind`
(`write`, `fix`, `refactor` or `explain`), `prompt`, `target` (usually `solution.py`) and either `test` (a Python script that
imports from the target and prints `OK`) or, for `explain`, `answer_all` (regexes that must all match).
