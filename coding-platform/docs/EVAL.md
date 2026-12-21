# EVAL: the private 18-task coding benchmark

Files: `eval/tasks.py` (tasks + checks), `eval/run_eval.py` (runner), `eval/report.py` (tables),
`eval/bench.py` (speed/memory), `eval/results/` (raw JSON). Measured results are in [BENCHMARKS.md](BENCHMARKS.md).

## What it is

18 small Python tasks, run against one local model through Ollama `/api/chat` with `temperature 0`, `seed 7`,
`num_ctx 4096`. Each task is a prompt (plus starter files shown inline) and an automatic check.
The model must reply with the complete new file in one ```python block; the runner writes it to a scratch
folder under `ai\tmp\eval\<task>`, writes the hidden test next to it, and runs it with the venv Python
(scrubbed environment, 20 s timeout, static deny-list for `subprocess`, `os.system`, `socket`, `eval(`, ...).
**The deny-list is a guard, not a sandbox**: do not point this at models you do not trust.

Metrics recorded per task: pass/fail, whether the first attempt passed, per attempt wall seconds, generated tokens,
prompt tokens, decode tok/s, prefill tok/s, load time.

`-Repair N` gives the model up to N extra attempts after a failed check: it is shown the failing output and asked
for a corrected file. `pass_first` = passed on attempt 1; `pass_final` = passed within 1+N attempts.

Runner behaviour (updated 2026-12-16): explain tasks are tried once even with `-Repair` (at temperature 0 a retry with the
same prompt returns the same reply). The runner records free RAM at the start of each invocation (`free_ram_mb_log`) and
per task (`free_ram_mb`). With `--resume`, tasks that only errored (e.g. server HTTP 404) are removed and re-run, and the
error is kept under `rerun_after_error`; `--only e03` limits a run to matching task ids.

## Categories (18 tasks)

| Kind | Count | Tasks |
|---|---|---|
| write | 7 | w01_fizzbuzz, w02_roman, w03_wordfreq, w04_lru, w05_bizdays, w06_config, w07_intervals |
| fix | 5 | f01_chunk, f02_mutable_default, f03_median, f04_slugify, f05_bsearch (hangs; checked with timeout) |
| refactor | 3 | r01_area, r02_cart, r03_typehints |
| explain | 3 | e01_complexity, e02_default_arg, e03_regex |

## Check types and their weaknesses

- **write**: hidden asserts import `solution.py` and print `OK`. Strong for the cases tested, but only the cases
  the author thought of; code can pass 4 asserts and still be wrong elsewhere.
- **fix**: the prompt shows a *visible* failing test; the *hidden* test is stricter (more cases). Passing the visible
  test is not enough, which is intentional, but it also means a fail can be a legitimate alternative reading.
- **refactor**: hidden behaviour test plus, for some tasks, an AST structure check (e.g. r03 requires no `for`
  statement). The structure checks are literal: a correct refactor shaped differently can fail them.
- **explain** (3 tasks): the reply is checked with **regular expressions** (`answer_all`: every pattern must match).
  This is the **weakest check**: it rewards mentioning the right keywords, can pass a wrong answer that uses them,
  and can fail a correct answer worded differently. Treat the 3 explain results as indicative only.
- Single run at temperature 0 with a fixed seed: no variance estimate. One task = 5.6 percentage points.
- Only Python, only short single-file tasks. This says nothing about large-repo editing, multi-file context,
  long sessions or tool use.

## Contamination warning

The tasks are my own small variants of very common exercises (FizzBuzz, LRU cache, interval merge, roman
numerals, median, slugify...). Models have almost certainly seen near-identical problems in training, so scores
are likely **optimistic** compared with unfamiliar real work. The set is also tiny and private to this repo:
**do not publish the tasks or tune prompts/models on them**, or the score stops meaning anything. Do not compare the
numbers with public leaderboards; the suite is not calibrated against them.

## How to run

```powershell
scripts\ai.ps1 eval -Model qwen2.5-coder:7b -Repair 2   # writes eval\results\qwen2.5-coder_7b__r2.json
scripts\ai.ps1 eval -Model qwen2.5-coder:1.5b           # repair 0 -> ...__r0.json
scripts\ai.ps1 bench -Model qwen2.5-coder:7b            # speed/memory; merges into eval\results\bench.json
ai\venv\Scripts\python.exe eval\report.py --out eval\results\report.md
```

The 7B takes roughly 45 s per task on this laptop (about 15 min for all 18, more with repair), so run it in
the background. Close other heavy apps first or the speed numbers are noisy; `bench.py` records free RAM
before each run so you can judge how noisy it was.
