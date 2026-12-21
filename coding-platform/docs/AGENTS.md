# Coding agents

All agents are launched through `python tools\agents.py` and talk to the local gateway (`http://127.0.0.1:8787/v1`, OpenAI-compatible,
key read from `ai\run\gateway-key.txt` and passed by environment variable only). `config\agents.json` is the registry (other tools read it:
keep its field names; new information is added as new fields).

```
python tools\agents.py list
python tools\agents.py ask <id> "Reply with the single word OK." --model local-ollama:qwen2.5-coder:1.5b
python tools\agents.py run <id> --repo R          # real work in a throwaway git worktree
python tools\agents_bench.py run <id> ...         # measured bench, see docs\AGENT-BENCH.md
```

Each agent has a private HOME under `ai\agents\home\<id>`. The newer builders also redirect `APPDATA`, `LOCALAPPDATA` and `TEMP` into that
folder, so nothing is written under `C:\Users\<you>`. This is a guard rail, not an OS sandbox: the agents run with your Windows rights.

`wired` in agents.json is honest: `verified` = a real reply came back through the gateway; `wired` = it reaches the gateway but did not finish
cleanly on the test model; `installed` = binary starts only. `score` / `bench_date` / `bench_model` are written by the bench. `mcp` is `true`
when the agent's own MCP listing shows Playwright, `"configured"` when the config is written but not listed, `false` otherwise.

## Added in this pass (2026-12-16)

| id | what / source | how it takes the gateway | smoke test (1.5B) |
|---|---|---|---|
| goose | Goose 1.63.0, GitHub release zip (`aaif-goose/goose`), sha256 matches the release digest; no curl\|sh | `GOOSE_PROVIDER=openai`, `OPENAI_HOST`, `OPENAI_BASE_PATH`, `goose run --no-session -t` | OK |
| crush | Crush 1.0.0, GitHub release zip, sha256 checked against `checksums.txt` | `crush.json` provider `type: openai-compat`, key as `$KD_GATEWAY_KEY`; `crush run -y -q` | OK |
| aichat | aichat 0.30.0, GitHub release zip, sha256 matches the release digest | `config.yaml` client `openai-compatible`; key via `GATEWAY_API_KEY`. A chat/shell assistant, not a file-editing agent | OK |
| gptme | PyPI 0.39.0, own venv | model `local/<name>` + `OPENAI_BASE_URL` | OK |
| open-interpreter | PyPI 0.4.3, own venv. Needed `litellm==1.55.12` (newer litellm tried to build with Rust) and `setuptools<81` | litellm `openai/<name>` with `--api_base`; the message is piped on stdin (no one-shot flag) | OK |
| grok-cli | npm `@vibe-kit/grok-cli` 0.0.34 (community, not xAI's), installed with scripts off | `--base-url`, `GROK_API_KEY` | OK |
| nanocoder | npm `@nanocollective/nanocoder` 1.32.0, scripts off | provider in `agents.config.json`, key as `$KD_GATEWAY_KEY`, `NANOCODER_TRUST_DIRECTORY=1` | OK |
| smolagents | PyPI 1.26.0 (+ `[openai]` extra) | `smolagent --model-type OpenAIModel --api-base` | reaches the model; the 1.5B cannot follow its `<code>` format and runs to max steps |
| mercury | npm `mercury-tech-cli` 1.1.7 (fixed, see below) | `MERCURY_COMPAT_BASE_URL`, `MERCURY_COMPAT_API_KEY`, `MERCURY_COMPAT_MODELS`; `mercury run --model` | see agents.json |

### Mercury fix
The launcher unpacks its 234 MB release archive in `os.tmpdir()` and then moves files into `%LOCALAPPDATA%\Mercury`; with TEMP on C: and the
target on D: that is the EXDEV failure. With `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `TEMP`, `TMP` and `MERCURY_HOME` all pointing at
`ai\agents\home\mercury` it installs cleanly (npm package installed with `--ignore-scripts`, first launch does the install; its checksum is
verified against the release's `SHA256SUMS.txt`). Mercury 1.1.7 also needs Node 26.14+: the official nodejs.org v26.15.0 zip (sha256 checked)
is unpacked in `ai\tools\node-v26.15.0-win-x64` and used only for Mercury through `MERCURY_NODE`. Note: a `C:\Users\<you>\AppData\Local\Mercury\bin`
folder left by the earlier failed attempt still exists; it is not used and was not touched.

## Skipped (see `skipped` in agents.json for the reasons)
Plandex (server based, stale), llxprt-code (needs a Bun runtime fetched by its postinstall; installed with scripts off, not run), forgecode
(postinstall downloads a binary, not evaluated), SWE-agent (Docker), Gemini CLI (Google API only), Claude Code, Roo Code (archived), Talyn, Orbi.

## MCP
`config\mcp.json` (owned by the platform session) lists `playwright` (stdio) and `figma` (remote, needs your own OAuth sign-in, never done by
an agent). `tools\agents.py` writes them into each agent's private config: Playwright is on by default, Figma only when `KD_FIGMA_SIGNED_IN=1`,
everything off when `KD_NO_MCP=1` (the bench sets this: 25 tool schemas swamp a small local model).
Checked with the agents' own listing commands: opencode, kilo and qwen show `playwright` as connected; codex and hermes list it as enabled.
Written but not listed by an agent command: continue-cli, mistral-vibe, openhands, openclaude (passed with `--mcp-config` at run time), crush, nanocoder.

## WTAgent (not wired, on purpose)
`wtagent` (npm 1.0.8) turns the web chat sites (ChatGPT, Claude, Gemini, DeepSeek, Grok, Kimi, GLM) into a coding agent by driving a Chrome/Chromium
window through a dedicated profile. It does not use the gateway, no API key is involved, and everything it sends goes to those sites. To use it
you must: have Chrome or Chromium installed; start `wtagent` yourself; sign in to the chosen site in the browser window it opens (the login lives
in its own Chrome profile); accept that the sites' terms may forbid automation and that code leaves this PC. No part of this project signs in for
you or stores credentials, and `agents.py` refuses to launch it.

### Mercury smoke test
On 2026-12-18, Mercury reached the gateway on the 1.5B and returned a response, but the response asked what action to take with its Schedule tool instead of answering OK. Its registry status is therefore wired, not verified.

## Status levels (tools/agent_registry.py)

The Agents view and `python tools/agent_registry.py status` show one level per agent, earned from evidence on the machine, each needing the one before it:

| Level | Evidence |
|---|---|
| available | listed in `config/agents.json` |
| installed | its program or entry script exists on disk |
| configured | the launcher wrote its private config and built a command line |
| connected | the gateway it talks to answers an authenticated request |
| operational | a recorded smoke run (`agent_registry.py smoke <id>`) got a real reply through the gateway; a wiring check, not a coding test |
| tested | the agent bench re-ran pytest after the agent worked and it passed at least once |

"Fully integrated" means tested. Capabilities (how an agent edits files, whether it needs reliable tool calls, MCP, known limits) are in `config/agent-capabilities.json`. Evidence files live under `ai/` and are not committed.
