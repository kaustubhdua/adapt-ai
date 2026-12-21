# Automatic routing (`tools/auto.py`)

You never pick a skill or an agent. Give a prompt; `auto.py` classifies it, applies the matching skill when one fits, ranks the
installed agents, runs the best one in a throwaway git worktree and fails over to the next one when it breaks.

```powershell
scripts\ai.ps1 plan "fix a failing pytest" -Repo D:\proj          # JSON: task_type, skills, ranked agents, reasons. Runs nothing.
scripts\ai.ps1 do   "fix a failing pytest" -Repo D:\proj -Test "python -m pytest -q" [-MaxAgents 3]
scripts\ai.ps1 task D:\proj "fix a failing pytest" -Test "..."    # no -Skill given -> the skill is picked automatically (Aider runs)
python tools\auto.py plan "prompt" [--repo R]
python tools\auto.py do   "prompt" --repo R [--test CMD] [--max-agents 3] [--timeout 900]
```
`-Skill none` turns the skill off for `task`; `-Skill <id>` still forces one. `auto` never merges: it prints the review and merge
commands and you run them.

## 1. Plan

* **Task type** (rules only, no model): `bugfix feature refactor review tests explain frontend backend devops data docs security git/pr other`.
  Weighted regexes on the prompt, plus file hints (extensions named in the prompt, e.g. `.tsx`/`.css` -> frontend, `.sql` -> backend,
  `Dockerfile`/`.yml` -> devops; a named file that exists in `--repo` counts too). Explicit actions (fix, review, write tests,
  refactor, ...) beat bare domain words (api, css) so "fix the css" is a bugfix and "add a REST endpoint" is backend.
* **Skills** (0, 1 or 2): one *curated* skill per type when the classification is confident (score >= 5), e.g. bugfix ->
  `superpowers:systematic-debugging`, tests/feature -> `superpowers:test-driven-development`, review -> `engineering:code-review`,
  frontend -> `frontend-design:frontend-design`, security -> `backend-design:security-discipline`, docs -> `engineering:documentation`.
  The second slot is a `tools/skills.py suggest` (BM25) hit, accepted only if it is `coding_relevant`, from a generic engineering
  plugin (vendor plugins such as databricks/datahub/twilio only when the prompt names the vendor), in a skill category that makes
  sense for the type, and scores >= 12 (a hand-set heuristic from ~7 spot checks, not a measured optimum). `explain`, `data`, `other`
  have no curated skill, so a weak prompt gets **no skill** by design.
* **Agents**: every agent in `config/agents.json` that `tools/agents.py` can launch (editor plugins, web-chat drivers and "not
  installed" entries are dropped; Aider is run through `tools/agent.py`). Rank combines wiring status and task preference with the latest
  local 7B bench score (0-3), weighted from -4 to +4. This lets measured edits outrank one-word smoke tests. aichat is excluded from
  repository-edit tasks because it is a chat/shell assistant, not an autonomous editor. The three-task bench remains a small sample; it
  does not predict quality on different models or large repos.
* Each plan carries a one-line `reason`.

## 2. Do

1. Final prompt = trimmed skill text (<= 40% of a 5500-token budget, `skills.trim_skill`) + `ctx` context (<= 35%, skipped silently
   if the index/embedder is unavailable) + your task (never cut below 25% of the budget). Budget is chars/4 estimates.
2. Agent #1 runs in a new worktree between a BEFORE and an AFTER checkpoint commit (helpers reused from `tools/agent.py`:
   `validate_repo`, `scrubbed_env`, `git`). Aider is run via `tools/agent.py --gateway` (its own worktree, checkpoints, then an independent test run).
   Tests run after the requested edit; Aider is not asked to test the intentionally failing baseline first.
3. Your `--test` command is re-run on the final tree. Failure reasons that trigger failover: timeout, crash (exit != 0),
   rate-limit/quota text in the output (429, usage limit, quota, overloaded...), no file changes, tests still failing.
4. On failure the worktree is `reset --hard` to the BEFORE checkpoint (and cleaned) and the next agent in the ranking runs, up to `--max-agents`.
5. Output ends with a `RESULT:{json}` line (attempts, failures, winner, review/merge commands).

## 3. UI hooks (`tools/server.py`, JSON only)

* `POST /api/auto/plan {prompt, repo?}` -> the plan above.
* `POST /api/chat` and `POST /api/task`: when `skill` is empty or `"auto"` the skill is chosen from the prompt (`"none"` = no skill; any
  other value is used as typed). The task response keeps `id` and adds `skill, agent, suggested_agent, task_type, reason, auto`; the
  chat stream's first event gains `"auto": {skill, agent, task_type, reason, auto, skills, agents}`. `/api/task` still runs Aider
  (`agent` says so); send `"agent": "auto"` to run `tools/auto.py do` with failover instead. Token and Host/Origin checks unchanged.

## 4. Measured facts

**Classification accuracy** (`tools/tests/test_auto.py`, run by the unit tests): 103/104 = 99.0% on the combined labelled set.
Read that number carefully, because the set is not independent of the rules:
* 52 prompts were written together with the first rules; first pass 49/52, then rules adjusted (52/52 minus one label ambiguity).
* Held-out set 1 (26 fresh prompts, written before broadening the rules): **14/26 = 54%** on the first run, which showed the vocabulary was too narrow. Rules were then broadened (this is tuning on that set).
* Held-out set 2 (26 fresh prompts, written after that): **23/26 = 88%** on its single untuned run; the three misses were then fixed, so it is now in-sample too.
* The one remaining miss is a label ambiguity ("implement pagination for the results table" -> backend, labelled feature).
A realistic expectation for unseen prompts is therefore about 85-90%, not 99%. It is rule-based: odd phrasing falls to `other`.
Regression guard: the test fails below 85% on the combined set.

**Tests**: failover order, stop at first success, timeout / no-change / limit / failing-test failover, `--max-agents`, worktree reset,
user's repo untouched, no-skill-on-weak-match, vendor-skill filter, budget trimming, tolerant context failure, server hook shape.
Fake agents only, no model. Full suite: `python -m unittest discover -s tools\tests`.

**Real plumbing run** (private gateway on :8790, local provider forced to `qwen2.5-coder:1.5b` on CPU, repo `ai\tmp\demo-repo`,
`average()` has an injected `+ 1` bug, test = `python -m unittest -q`, prompt "fix the failing test in test_mathx.py: average returns the wrong value"):
* plan: type `bugfix`, skill `superpowers:systematic-debugging` (curated), agents `aider > pi` (prompt ~2.4k tokens).
* Attempt 1, Aider (top rank): **timed out** at the 600 s limit, no diff, tests not reached. It exposed a real bug in my first `run_cmd`
  (it killed `agent.py` but the Aider grandchild kept the pipe open and the run hung ~19 min). Fixed: the whole process tree is killed
  on timeout (`kill_tree`, unit-tested with a grandchild).
* Attempt 2, Pi (run separately with the fixed code, `--agents pi`): exit 0 after 116 s, **no file changes**, tests still failing -> reported
  as failure "no file changes", worktree reset to the BEFORE checkpoint.
* Outcome: **no diff and no passing tests from either agent with the 1.5B model.** This only shows the plumbing (plan, prompt build,
  worktree, checkpoints, timeout, failover reasons) works end to end; it says nothing about quality with the 7B or a free hosted model.
  The failed attempts left branches `ai/20261216-053858`, `ai/20261216-110351`, `ai/auto-pi-*` in the demo repo (`git branch -D` them if unwanted).


## 5. Known limits

* The 2026-12-18 local 7B bench is intentionally given more weight than a one-word wiring check. It remains a small three-task sample, not a broad quality guarantee.
* BM25 second skill is rarely chosen (floor is strict) and its threshold is a heuristic.
* `explain`/`review`/`git/pr` tasks still go through a code-editing agent; ask for the answer in the prompt and ignore the diff, or use chat.
* Aider attempts leave their own worktree/branch (not reset, each attempt is a fresh worktree). Branches of failed attempts are kept for inspection.
* Guard rail, not an OS sandbox (same as `tools/agent.py`).

## 6. UI skills (added later)
Frontend routing now prefers the design sets: plain UI work -> `taste-skill:design-taste-frontend`; redesign/polish/landing page ->
`impeccable:impeccable`; animation, gestures, layout shift, transitions -> `emil:animate`; UI audit/review -> `impeccable:audit`
(`UI_REFINE` in `tools/auto.py`; ids missing from the catalogue are skipped). For frontend plans, `verify_with` mentions the `playwright`
MCP server when `config/mcp.json` lists it. Unit-tested with a fake catalogue; real-model quality unmeasured.

**7B end-to-end edit** (2026-12-18, CPU, throwaway fixture `ai\tmp\bench\aider-t1-121151`): auto selected Aider for a small one-line bug fix, edited an isolated worktree, and the platform's independent `pytest` check passed. Wall time was **216.1 s**. The source fixture was untouched; the generated branch/worktree was left for review and was not merged. This verifies the fixed tool-path and auto/Aider/test flow, not broad coding quality; the separate three-task bench above remains 2/51 passes.
