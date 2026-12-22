# Coding platform (Adapt AI extension)

A local coding-agent platform built on top of Adapt AI's idea of running models that fit your hardware. It adds an OpenAI/Anthropic-compatible gateway that switches between free model providers and local Ollama, launchers for about 25 open-source coding agents, automatic skill and agent selection, hybrid code search, a private benchmark and a React UI.

Status: developed and measured on one Windows 11 laptop (Ryzen 7 5700U, 15 GB RAM, CPU only). Scripts are PowerShell; paths in the docs refer to that machine (`D:\kd ai`). See `docs/ROADMAP.md` for what works and what is still missing.

Install every coding agent from pinned sources with `scripts/install-agents.ps1` (`-List` shows what it would do). Hosting, and why only the UI fits on Vercel: `docs/HOSTING.md`.

Not included: models, virtual environments, imported skills, personal training data and the private benchmark tasks. They live in the git-ignored `ai/` folder and are recreated by `scripts/setup.ps1` and the import commands.

---

## Code Relay: a free coding AI on your own laptop

Everything lives in this folder (`D:\kd ai`). Models, Python and caches go in `D:\kd ai\ai`. Nothing is installed globally except Ollama and Node, which were already on the machine.

## The honest summary

- It runs **offline on your CPU**. No GPU is usable here, so it is slow: about 3 tokens per second on the 7B model and about 11 on the 1.5B, measured on this laptop with other apps open (see `docs/BENCHMARKS.md`).
- On my private 18-task coding test the **7B passed 14, the 1.5B passed 7**. Small tasks, one file each. That is not Claude. Expect it to handle short functions, small bug fixes, tests and explanations. Expect it to struggle with large multi-file changes and long reasoning.
- The **gateway** adds free cloud models (Cerebras, Groq, OpenRouter and others) that are much faster and bigger. When one hits its daily limit it switches to the next, waits for resets, and falls back to your PC. I have **not tested it with any real provider key**, so provider limits and speeds are unmeasured.
- Free cloud tiers change often. Limits in `docs/PROVIDERS.md` were read from public pages on 2026-12-15; several entries are marked unverified.
- Your own paid API key is optional and off by default.

## First use

Open PowerShell in `D:\kd ai`:

```powershell
scripts\doctor.ps1          # checks everything, changes nothing
scripts\ai.ps1 ui           # starts Ollama + the web app, opens http://127.0.0.1:8765/
```

First time on a new machine: `scripts\setup.ps1` (installs Python 3.12 via winget, creates the venv, pins Aider 0.86.2, builds the UI). It never downloads models over 2 GB without you running the pull yourself.

Stop everything this project started: `scripts\stop.ps1` (add `-All` to also stop Ollama).

Start everything automatically when you log in to Windows: `scripts\autostart.ps1` (`-Status` to check, `-Remove` to undo).

## Daily workflow

| I want to | Do this |
|---|---|
| Ask a coding question | Web app, **Chat**. Or `scripts\ai.ps1 chat "question"` |
| Fix a bug or make a change in a repo | **Fix a repo**, or `scripts\ai.ps1 task D:\code\app "what to change" -Test "python -m pytest -q"` |
| Run a list of jobs unattended | **Task queue**, or `scripts\ai.ps1 work tasks.txt -MaxTasks 10 -MaxMinutes 120` |
| Find code by meaning | **Search code** (index the repo first) |

How a task is kept safe: the agent works in a **throwaway git worktree on its own branch**, with a checkpoint commit before and after. Your repo is not edited. You review with the `git diff` command it prints and merge yourself. It also scans the diff for secrets and runs with a scrubbed environment. This is a guard rail, not an OS sandbox (Windows Home has no Sandbox, and Docker is not installed), so only point it at repos you are happy for a local model to edit.

Queue file format, one task per line: `D:\code\shop | Add input validation to checkout() | python -m pytest -q` (test command optional, `#` starts a comment).

## Coding agents, skills and "auto" (the Claude Code replacement part)

You do not have to pick an agent or a skill. `scripts\ai.ps1 do "fix the failing test" -Repo D:\code\app -Test "python -m pytest -q"` classifies the prompt, applies a matching skill, tries the best agent in a throwaway worktree and fails over to the next one if it breaks (details: `docs\AUTO.md`). `scripts\ai.ps1 plan "..."` shows what it would pick without running anything. The web app's Chat, Fix a repo and Task queue use **Auto** by default and show the plan under the prompt box.

- **Agents** (`scripts\ai.ps1 agents`, details in `docs\AGENTS.md`): about 25 terminal agents are registered in `config\agents.json` (Aider, OpenCode, Qwen Code, Codex, Kilo, Cline, Pi, Goose, Crush, gptme, Open Interpreter, OpenHands, Hermes and more). Each runs with its own private home folder, pointed at the local gateway, and each has a status: `verified` only means it answered a one-word prompt through the gateway, **not** that it edits files well. `docs\AGENT-BENCH.md` holds the real edit-and-test results (3 tiny tasks per agent on the 7B) once the bench has finished; until it exists, treat agent quality as unknown. Run one by hand: `scripts\ai.ps1 agent opencode D:\code\app`.
- **Skills**: Agent Skills (SKILL.md folders) imported from local sources you choose, for example installed Claude Code plugins or public skill repos; nothing is bundled here, searchable in the app's Skills view or `scripts\ai.ps1 skills suggest "query"`. They are plain text instructions, trimmed to a token budget and added to the prompt automatically when the prompt matches. Their helper scripts are never run. 
- **Tools (MCP)**: Playwright (browser testing, headless Edge) is wired into the agents that support MCP, listed in `config\mcp.json`. Figma needs you to sign in with Figma yourself; set `KD_FIGMA_SIGNED_IN=1` afterwards.
- **Claude Code itself** can use the gateway too (it speaks the Anthropic message format at `/v1/messages`), but I have not run the Claude Code CLI against it, so that is untested.
- **Add a free-cloud key safely**: `scripts\add-key.ps1` lists providers; `scripts\add-key.ps1 groq` asks for the key with hidden typing and stores it as a Windows user environment variable only.

## Tasks, several agents at once, and GitHub

- **Tasks view.** Every task is kept in a local database (`ai\run\tasks.db`) with its history, so it survives restarts. Running tasks stream their output live; you can cancel one, resume one a restart interrupted, and open a draft pull request for a finished one (needs `GITHUB_TOKEN`, see `docs\GITHUB-INTEGRATION.md`).
- **Several agents on one task.** `python tools\orchestrator.py run "<task>" --repo D:\code\app --plan auto --test "python -m pytest -q" --review` asks a model to split the task, runs independent parts in parallel in separate git branches, merges them in order, runs your tests and has a model review the result. Your branch is never touched; you get an integration branch to review. On the local 7B this is slow and failed on a two-module task (see `docs\ARCHITECTURE.md`).
- **Which agents really work.** `python tools\agent_registry.py status` (and the Agents view) shows each agent's level from evidence on this PC: installed, configured, connected, operational (a real reply), tested (passed a real coding task).
- **What the code base looks like.** `python tools\repo_intel.py summary <repo>` (also `find`, `impact`, `endpoints`, `tests`, `hotspots`).

## Switching models

`config/models.json` lists the models by role (autocomplete, embed, fast, strong). Change the tag there, then pull it:

```powershell
ollama pull qwen2.5-coder:14b    # about 9 GB, fits in 15 GB RAM only if other apps are closed
```

Only the Qwen2.5-Coder 7B and 14B are realistic on 15 GB RAM. Bigger coding models (Qwen3-Coder 30B, Devstral 24B, GLM-4.7-Flash, gpt-oss 20B) need 24-32 GB. The 14B is **not installed** (needs your OK: about 9 GB). `nomic-embed-text` (code search) is installed.

Updates are pinned and manual: `scripts\update.ps1` shows what is newer; `-Apply aider|ui|model` changes one thing.

## Adding free cloud providers (the auto-switching part)

1. Make an account at a provider listed in `docs\PROVIDERS.md` and create an API key. Do this yourself in the provider's website.
2. Store it as a Windows environment variable, in PowerShell (paste your own key):
   ```powershell
   [Environment]::SetEnvironmentVariable('GROQ_API_KEY','PASTE_KEY_HERE','User')
   ```
   Keys are only ever environment variables. Never put them in a file or in git. `doctor.ps1` scans the project for key-like strings.
3. Restart: `scripts\stop.ps1`, then `scripts\ai.ps1 gateway`. Open **Providers** in the app to see which are ready.

How it behaves: providers are tried in the order in `config/providers.json`. A 429 or quota error puts that provider on cooldown (until it says to retry, or until 00:00 UTC for daily quotas) and the next one is used. If everyone is cooling it waits for the first to reset, up to a limit. The local model is the last stop. Your limit on work: `AI_BUDGET_REQUESTS` / `AI_BUDGET_TOKENS` per day (0 = unlimited), and `--max-tasks` / `--max-minutes` for the queue. When the budget is hit it stops; it never silently spends money.

**Privacy.** Providers that may train on your prompts (Mistral, Gemini, OpenCode Zen and others) are skipped unless you set `AI_ALLOW_TRAINING_TIERS=1`. Set `AI_LOCAL_ONLY=1` to force everything onto your PC. Do not send private code to a free cloud tier.

Your own paid key (optional): set `AI_ALLOW_CLOUD=1`, `AI_CLOUD_MODEL` and that provider's key variable. The router only uses it for hard tasks you flag, never by default.

**Find out how good each free model really is:** `scripts\ai.ps1 evalgw groq:openai/gpt-oss-120b -Repair 2` (provider name, colon, model id) runs the same 18 private tasks on that model and adds it to the results table. Only the benchmark tasks are sent, never your code. Its speed column is wall-clock including network, so don't compare it with local tokens/second.

`scripts\ai.ps1 probe` lists the models each keyed provider offers, so you can pick coding models by name.

## Troubleshooting

- **"Ollama is not running"**: `scripts\start.ps1`. If models look missing, check `OLLAMA_MODELS` is `D:\kd ai\ai\ollama-models` (`doctor.ps1` shows this).
- **Very slow or out of memory**: free RAM was often 1-5 GB here because other apps were open. Close them, or use the 1.5B model.
- **Gateway returns 401**: the key is in `ai\run\gateway-key.txt`; the app and scripts read it for you.
- **Gateway returns 429**: every provider is limited and the wait would be longer than allowed. Try later or raise the wait.
- **Port in use**: UI is 8765, gateway 8787 (`AI_GATEWAY_PORT`).
- **A task made no change**: open its log in `ai\logs\ui-tasks\` or the branch it printed.

## Disk and licences

- `ai\ollama-models` 6.6 GB, `ai\venv` 0.6 GB, `ai\venv-jarvis` 0.4 GB (optional), caches about 0.2 GB. C: is kept light; Ollama itself and the pre-existing Node install are on C:.
- Licences: Ollama MIT. Aider Apache-2.0. Qwen2.5-Coder 1.5B/7B/14B Apache-2.0 (the 3B uses a different licence; not used). React Bits MIT with Commons Clause (kept in `ui/src/reactbits/LICENSE-react-bits.md`). Per-tool decisions for everything you asked about are in `docs/DECISIONS.md`.

## Where things are

`config/` models and providers · `tools/` router, agent, gateway, UI server · `scripts/` start, stop, doctor, update, ai · `eval/` the private benchmark · `train/` optional fine-tune kit (written, **never run on a GPU**) · `docs/` decisions, benchmarks, providers, training.

## Optional next steps

Fine-tuning (`docs/TRAINING.md`) can specialise a 7B on your own repos using a free Kaggle GPU. It will not make a 7B match Claude. Judge it with the 18-task eval before and after.
