# Roadmap: heavy coding on free and local models

Written 2026-12-16 from web research (sources at the end) plus what was measured on this laptop. Anything not measured here is marked.

## The honest starting point

- **Model size is the limit, not the tooling.** This laptop is CPU-only with 15.3 GB RAM (often under 5 GB free). The 7B model measured 14/18 on my private small tasks at 3-5 tokens/second. Heavy work (multi-file features, long debugging) needs a much stronger model.
- **A bigger local model does not fit.** Unsloth's page for Qwen3-Coder-30B-A3B (3B active parameters, the best small MoE) says its 4-bit version needs about 18 GB of memory for 6+ tokens/second. Here that is more than all the RAM. The only local step up is the 14B (about 9 GB download, needs your OK).
- **The strong open models exist, but only as hosted APIs.** Reported results (search excerpts, not measured by me): on the official bash-only `mini-SWE-agent` scaffold, MiniMax M2.5 scored 75.8% on SWE-bench Verified close to the best closed models (Feb 2026); later reports put DeepSeek V4 Pro, GLM-5.x and Kimi K3 near the top, and Qwen3-Coder 480B is Apache-2.0. Vendor leaderboards are not independent, and none of this was run on your tasks.
- **Free hosted tiers change.** Kilo's free list currently holds only two NVIDIA Nemotron models (which may log prompts). The strongest practical route is one or two free-tier keys (Groq `gpt-oss-120b`, Cerebras, OpenRouter free) plus, optionally, your own cheap paid key. Reported DeepSeek V4 Flash price: $0.14 / $0.28 per million tokens, which is a few cents for a heavy task. Never set up unless you choose to; off by default.

So the plan is: **strong hosted open model for the thinking, a good harness around it, your laptop as the offline floor.**

## Phases

| # | Goal | What gets built | How we know it worked | Status |
|---|---|---|---|---|
| 0 | Plumbing | Gateway with failover, 25 agents, auto routing, skills, MCP, UI | 138 unit tests pass | done |
| 1 | Pick the agents that really edit code | `tools/agents_bench.py`: 3 tiny edit-and-test tasks per agent on the 7B, pytest decides | `docs/AGENT-BENCH.md` | running (about 48 of 60 tasks done) |
| 2 | One real end-to-end build | A notes web app (store, HTTP API, page) with 8 acceptance tests, given to the platform through the UI on 2026-12-21 | Tests pass | **failed**: Aider, OpenHands and OpenCode each hit the 15-minute limit on the local 7B without a passing result. Found and fixed on the way: agent timeouts that could hang for hours (OpenHands ran 4.5 h), and the gateway benching the busy local model. Re-run once a hosted model key exists |
| 3 | Strong model access | You add 1-3 keys with `scripts\add-key.ps1` | `scripts\ai.ps1 evalgw <provider:model>` pass rate per model on the 18 private tasks | needs you |
| 4 | Harness upgrades for heavy work | Verify-then-retry loop per task, architect (hosted) + editor split, repo map and search already in, bigger step and token budgets, automatic skill use | Same tasks, before vs after, on the hosted model | not started |
| 5 | Heavy-task benchmark | 10 multi-file tasks (features across 3+ files, failing-test bug hunts) with automatic checks | Pass rate per model and per agent | 7 multi-file tasks in `tools/agents_bench_heavy.py` (ids 4-10; each fails before and passes with a reference solution) |
| 6 | Other terminal clients on the gateway (optional) | Point an existing terminal coding client at `/v1/messages` | A real session completes a task; tool calls verified | untested |
| 7 | Fine-tune (optional) | Train on your own commits (Kaggle GPU, 898 examples ready) | Eval before vs after; keep only if it improves | yours to run |

## Gap list for heavy coding (2026-12-16)

Found on 2026-12-16: every agent except Aider failed the small bench because of the setup, not only the model. Ollama silently cut agent prompts to about 2k tokens (a 6,438-token OpenCode prompt became 2,050), and the 7B prints tool calls as JSON text. Fixed: 16k default context (`scripts/lib.ps1`) and tool-call repair in the gateway. The bench must be re-run before any agent is judged.

| A top hosted coding agent has | Here today | Gap to close | Who |
|---|---|---|---|
| A frontier model, 200k context | 7B on CPU, 16k context, 3-5 tok/s; no hosted key | One strong hosted open model (Groq/Cerebras/OpenRouter/NVIDIA free tiers, or a cheap DeepSeek/GLM key) | you add the key, I measure it |
| One polished agent loop | 25 agents; only Aider proven to edit (2/3 small tasks) | Pick one primary: OpenCode (the most-starred open agent, with plan/build model slots, subagents, MCP, a `skill` tool) plus Aider as the local fallback editor | me: re-run bench, then the heavy tasks |
| Skills load themselves | Auto mode injects skills for one-shot tasks; OpenCode and Kilo now get matching skills (or a core set of 14 for interactive sessions) in their own skills folder | done, but not yet seen used by a model |
| Plan mode, todo lists, subagents, compaction, hooks | Depends on the agent; OpenCode has most of them | Verify each one in OpenCode against the gateway with a hosted model | me, after a key exists |
| Checkpoints / rewind | Throwaway git worktree with before/after commits | Done for `ai.ps1 task/do`; interactive OpenCode sessions are not wrapped yet | me |
| Proven on your work | 18 small tasks, 4 heavy tasks written but never run | Heavy-task bench to 10, plus tasks replayed from your own repos' past commits that have tests | me |
| Always running | Logon task `KD AI platform` installed 2026-12-21 (`scripts\autostart.ps1`, remove with `-Remove`); `start.ps1` no longer starts duplicate UI servers | done; first real logon not yet observed |
| Use another terminal client (option) | Gateway speaks `/v1/messages`; others report running terminal clients on DeepSeek/GLM this way | Run the real CLI against the gateway with a hosted model and check tool calls | me, after a key exists |

## What I expect (not promises)

- Offline on this laptop: small edits, tests, explanations. Not heavy work.
- With one good hosted open model through the gateway and the verify loop: much closer, but I will not claim parity with the top hosted agents until phase 5 shows it on tasks like yours.
- Keep a hosted agent as the fallback for the hardest 10-20% until the phase 5 numbers say otherwise.

## Sources (read 2026-12-16)

- Aider architect/editor results and local-model edit-format advice: aider.chat/2024/09/26/architect.html, aider.chat leaderboards.
- Open-weight coding rankings and prices: morphllm.com/best-ai-model-for-coding, kilo.ai/open-source-models, fireworks.ai/blog/best-coding-llms, swebench.com (bash-only table).
- Local MoE memory needs: unsloth.ai/docs/models/tutorials/qwen3-coder-how-to-run-locally.
- Kilo free models list: kilo.ai/landing/free-models.
