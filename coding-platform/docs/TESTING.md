# Testing

Updated 2026-12-22.

## Categories and where they run

| Category | What | Where | Real or isolated |
|---|---|---|---|
| Unit | state machine, registry levels, gateway translation and repair, plan validation, remote-access rules, config writers | `tools/tests/`, GitHub Actions (Windows) on every push | isolated: no model, no agent |
| Integration (engine) | engine HTTP server in a thread: tasks persisted, cancel kills the process tree, re-attach after restart, CORS and token rules | `tools/tests/test_server_*.py`, GitHub Actions | real engine, real child processes; scripted agents |
| Orchestrator | worktrees, ownership waves, merges, conflicts | `tools/tests/test_orchestrator.py`, GitHub Actions | real git; scripted agent that writes files |
| Agent smoke | one real reply through the gateway per agent | `python tools/agent_registry.py smoke <id>`, local only | real agent, real model |
| Agent bench | real edit-and-test tasks; the bench re-runs pytest itself | `tools/agents_bench.py` (3 small), `tools/agents_bench_heavy.py` (7 multi-file), local only | real agent, real model |
| Model probes | a reply and a tool call straight to the provider | `python tools/model_registry.py probe <provider:model>`, local only | real provider |
| Private eval | 18 coding tasks with hidden checks; the task file is kept out of git | `eval/run_eval.py`, local only | real model |
| UI | build | GitHub Actions | build only; no browser tests in CI yet |

Scripted agents are used only to test the orchestration and engine code. They are never counted as evidence that an agent works: that needs a smoke run (operational) and a bench pass (tested), recorded under `ai/` on the machine that ran them.

## Commands

```powershell
python -m unittest discover -s tools/tests          # all unit and integration tests
python tools/agent_registry.py status               # agent levels from recorded evidence
python tools/agents_bench.py run aider              # real bench tasks for one agent
python tools/model_registry.py probe local-ollama:qwen2.5-coder:7b
```

The suite runs on plain Python 3.12 with no extra packages and an empty data folder, which is how CI runs it.
