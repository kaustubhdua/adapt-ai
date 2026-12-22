# Architecture

Status words used here: **tested** (automated tests pass and it was run for real on this machine), **implemented** (code and automated tests, not yet proven on a real task), **partial**, **planned**. Updated 2026-12-22.

## Pieces

| Piece | File | What it does | Status |
|---|---|---|---|
| Engine (local API server) | `tools/server.py` | HTTP API on 127.0.0.1:8765 for the UI: chat, tasks, agents, models, repo intel, assistant | tested |
| Task store | `tools/taskstore.py` | SQLite (WAL, migrations) with a state machine QUEUED → PLANNING → ANALYSING → ASSIGNED → EXECUTING → TESTING → DEBUGGING → REVIEWING → COMPLETED / FAILED / CANCELLED, retry and budget limits, checkpoints, restart recovery | tested: a real Aider task was recorded through an engine restart on 2026-12-21 |
| Single-agent runner | `tools/agent.py` | Aider in a throwaway git worktree with checkpoints, secret scan, test re-run | tested |
| Auto mode | `tools/auto.py` | classify the prompt, pick a skill, rank agents, fail over between them | implemented; the end-to-end notes-app build failed on the local 7B (all three agents timed out) |
| Orchestrator | `tools/orchestrator.py` | a model plans (or a plan file is given; a failed plan falls back to one subtask), role-based subtasks in waves, one worktree and branch each, file ownership, serialized merges with conflict detection, tests on an integration branch, then an optional independent model review of the merged diff (advisory, or blocking with `--require-review`) | implemented (8 tests with a scripted agent). Real run 2026-12-22, Aider on the local 7B, 2 subtasks: the first timed out at 20 minutes, the second finished and merged, tests failed. That run also exposed a defect, now fixed: a subtask ran although its dependency had failed |
| Agent launcher | `tools/agents.py` | builds the command line and private config for each of about 25 agents, pointed at the gateway | tested for the agents marked operational |
| Agent registry | `tools/agent_registry.py`, `config/agent-capabilities.json` | evidence-based levels: available, installed, configured, connected, operational (smoke reply), tested (bench pass) | tested |
| Gateway | `tools/gateway.py` | `/v1/chat/completions` and `/v1/messages` endpoints, provider rotation, cooldowns, budgets, tool-call repair | tested with local Ollama; no hosted provider key has been tested |
| Model registry | `tools/model_registry.py` | lists provider models; probes a model for a reply and native vs text tool calls | tested on qwen2.5-coder:1.5b |
| Repository intelligence | `tools/repo_intel.py`, `tools/ctx.py` | symbols, dependency graph, change impact, endpoints, tests, hotspots; hybrid keyword + embedding search | implemented |
| Repository Explorer and diff viewer | `tools/server.py` (`/api/files`, `/api/task/<id>/diff`), `ui/src/Repo.jsx`, `ui/src/Diff.jsx` | read-only file browsing inside a repo (no `..`, `.git` or secret-looking files), repo summary, endpoints, hotspots, what a file change affects; a task's changes as a coloured diff | tested (4 tests; checked in the browser on the adapt-ai clone: 83 files, 1,109 definitions, 5 endpoints) |
| CI status per task | `tools/server.py` `task_ci`, `/api/task/<id>/ci`, `ui/src/Tasks.jsx` | GitHub Actions runs for a task's pushed branch (latest run passed, failed, running or none), shown under its pull request; read-only, works without a token on public repos | tested (unit tests; read real runs on the adapt-ai repo) |
| Split builds | `tools/server.py` `split_plan`, `tools/orchestrator.py` `plan_from_tests`, `aider_runner` | a task that names two or more source files with their own test files goes to the orchestrator instead of one agent: one subtask per module, ordered by what each test file imports, run on the strong local model. Each Aider subtask gets the spec, its test and its dependencies read-only, then up to two fix rounds with the failing test output; a round that passes fewer tests is rolled back, and a round cut off by the time limit keeps the last tested round | tested (10 unit tests). Real runs 2026-12-22 on a 4-module, 13-test project with qwen2.5-coder:7b on CPU: before these changes one agent timed out with no change (0/13); after, 4/13 on the integration branch (bins 3/4, alerts 1/2; routes and api hit the 25-minute limit, which led to the keep-the-tested-round fix) |
| Code view (one conversation per folder) | `ui/src/Code.jsx`; `tools/server.py` `safe_base`, `keep_task`, `/api/task/<id>/keep`; `--base` in `auto.py`, `agent.py`, `orchestrator.py` | the default screen: one conversation per project folder. A question is answered with the repo as context; a change runs an agent on its own branch, streams its output, and shows the diff and test result. The next request starts from the previous change's branch, so changes build on each other before anything is merged; Keep merges the newest change into the branch the folder is on (refuses with uncommitted tracked changes, aborts on conflict, deletes nothing); Discard leaves the branch and the next request starts from before it. The stream reconnects until the task really ends; the engine sends a heartbeat during silent model time. Other tools moved under More tools | tested (4 unit tests for base and Keep). Real run 2026-12-22 on a small repo with qwen2.5-coder:7b on CPU: a question answered correctly; a fix (6 min 48 s, tests pass), then a follow-up built on it (8 min 45 s, tests pass), then Keep fast-forwarded main with both; the repo's 3 tests pass |
| Live agent output | `tools/auto.py` `run_cmd`, `KD_LIVE_AGENT` | agent output is copied into the task log about every 2 seconds while the agent runs, so the Tasks view streams it; colour codes stripped; output still goes to a file, not a pipe | tested (3 unit tests; seen in a real run) |
| Guarded terminal | `tools/terminal.py`, `/api/terminal`, `ui/src/Terminal.jsx` | one command at a time inside a repository, time limit, scrubbed environment; secret-reading commands refused, destructive ones need confirmation; local page only | tested (unit tests; checked in the browser) |
| Settings, audit, agent comparison | `tools/server.py` (`/api/settings`, `/api/audit`, `/api/devices`, `/api/bench`), `ui/src/Settings.jsx`, `ui/src/Compare.jsx` | which provider keys are set (presence only), remote access and devices (add or revoke from the local page), limits, recent audited activity; agents side by side on identical bench tasks | tested (unit tests; checked in the browser) |
| Agent bench | `tools/agents_bench.py`, `tools/agents_bench_heavy.py` | real edit-and-test tasks, pytest decides | tested (3 small + 7 multi-file tasks) |
| UI | `ui/` (React + Vite) | Chat, Fix a repo, Task queue, Tasks, Assistant, Repository, Providers, Search, Models, Agents, Skills; Connect screen when hosted | tested in the browser |
| Remote access | `tools/server.py`, `scripts/remote.ps1` | allowed origins, CORS, a separate remote token, tunnel requests never get the local page | implemented and tested by hand on a local test server; the live tunnel was not started |
| GitHub | `tools/github_int.py` | status, guarded push (never force, protected branches refused), pull requests, CI checks, issues | partly tested: status and the push refusal on the real repo; PR, checks and issues only against a fake API (no token here) |
| Assistant | `tools/server.py` + OpenJarvis | one-to-one chat through `jarvis serve` on loopback, analytics off | tested |

## Data flow for a task

1. The UI (or CLI) sends the task to the engine.
2. The engine stores it (QUEUED) and starts the runner as a child process (EXECUTING, pid recorded).
3. The runner creates a git worktree on a new branch, commits a checkpoint, runs the agent, commits again, runs the tests and prints `RESULT:{...}`.
4. The Tasks view follows the log and state live (`/api/task/<id>/stream`). A watcher thread records COMPLETED or FAILED with that result. After an engine restart, dead tasks are re-queued or failed, and live ones are re-attached.
5. The owner reviews the branch with the printed `git diff` and merges it; the platform never merges into the owner's branch.

## Planned, not built

- Users and sessions for the hosted UI (per-device tokens and rate limits exist).
- Docker execution backend and resource limits beyond timeouts.
- Tree-sitter or language servers for languages other than Python and JavaScript.
