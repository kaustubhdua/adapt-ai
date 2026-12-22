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
| Gateway | `tools/gateway.py` | OpenAI and Anthropic compatible endpoints, provider rotation, cooldowns, budgets, tool-call repair | tested with local Ollama; no hosted provider key has been tested |
| Model registry | `tools/model_registry.py` | lists provider models; probes a model for a reply and native vs text tool calls | tested on qwen2.5-coder:1.5b |
| Repository intelligence | `tools/repo_intel.py`, `tools/ctx.py` | symbols, dependency graph, change impact, endpoints, tests, hotspots; hybrid keyword + embedding search | implemented |
| Repository Explorer and diff viewer | `tools/server.py` (`/api/files`, `/api/task/<id>/diff`), `ui/src/Repo.jsx`, `ui/src/Diff.jsx` | read-only file browsing inside a repo (no `..`, `.git` or secret-looking files), repo summary, endpoints, hotspots, what a file change affects; a task's changes as a coloured diff | tested (4 tests; checked in the browser on the adapt-ai clone: 83 files, 1,109 definitions, 5 endpoints) |
| CI status per task | `tools/server.py` `task_ci`, `/api/task/<id>/ci`, `ui/src/Tasks.jsx` | GitHub Actions runs for a task's pushed branch (latest run passed, failed, running or none), shown under its pull request; read-only, works without a token on public repos | tested (unit tests; read real runs on the adapt-ai repo) |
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

- CI status per task in the UI (the Open pull request button exists; see docs/GITHUB-INTEGRATION.md).
- Users and sessions for the hosted UI (per-device tokens and rate limits exist).
- Docker execution backend and resource limits beyond timeouts.
- Tree-sitter or language servers for languages other than Python and JavaScript.
