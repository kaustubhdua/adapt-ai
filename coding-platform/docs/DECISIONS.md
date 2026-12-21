# Decisions

Format per item: **what it is · licence · runs on this laptop? · decision · why.**
Laptop: Ryzen 7 5700U (8c/16t), 15.3 GB RAM, no usable GPU (0.5 GB iGPU, so CPU-only). Facts below come from the projects' own pages
(GitHub / Hugging Face / Ollama library / npm / PyPI) read on 2026-12-15. Where I did not verify something, it says so.

## The eight items you asked about

1. **Amazon Ergo** · 1.1T-parameter MoE (55B active), 1M context, released Dec 1 2026 on Hugging Face (`Amazon-FMR/Ergo`). Weights are 626 GB even in MXFP4.
   Licence: "Amazon Ergo Open-Weights License" (free, with an acceptable-use policy; I read the summary, not every clause). 
   **Runs here: no** (needs a multi-GPU server). **Decision: cloud fallback only**, e.g. via Amazon Bedrock ($1 / $3 per million tokens in/out, quoted from its model card). Not installed.

2. **NVIDIA Nemotron 3** · family of hybrid Mamba-Transformer MoE models. Nano is 31.6B total / 3.2B active; Super and Ultra (550B) are far too big. The only size that fits here is **Nemotron-3-Nano-4B** (about 2.8 GB Q4 GGUF).
   Licence: NVIDIA Nemotron Open Model License — **I did not read the full text**; check it before commercial use.
   **Runs here: the 4B would.** **Decision: optional, not installed.** It is a general model, not a coding specialist, and Qwen2.5-Coder 7B is the better coding choice at similar speed. Revisit if you want a small general assistant.

3. **Unsloth** · fine-tuning library. AMD support covers RDNA discrete GPUs, Instinct and Strix Halo; on CPU-only machines only data/inference-style recipes work, **not training**. The 5700U's Vega iGPU is not supported.
   **Runs here: no (for its purpose).** **Decision: not installed.** Use a free cloud notebook if you ever want to fine-tune.

4. **colibri** (`JustVugg/colibri`) · C inference engine that keeps hot MoE experts in fast memory and streams cold ones from NVMe. Its published CPU numbers (about 26–30 tok/s for Qwen3-Coder-30B-A3B) were measured on machines with **61–64 GB RAM**.
   **Runs here: unproven.** You have 15 GB RAM and a 13–18 GB model download over a ~1 MB/s link. **Decision: not adopted.** Worth a test later; I will not quote its speeds as ours.

5. **OpenJarvis** (Stanford, Apache-2.0) · general personal-AI framework (agents, tools, memory, 8 built-in agents incl. a coding assistant preset). Its official Windows installer writes to `%LOCALAPPDATA%` on C:, pipes a third-party uv installer into `iex`, edits PATH and needs a Rust toolchain/MSVC for a mandatory native extension. **I read the installer and did not run it.**
   See "OpenJarvis result" at the bottom for what happened when I tried the PyPI package instead.
   **Decision:** not the coding harness. It is a general assistant framework, not coding-first.

6. **caveman** (`@caveman-ai/cli`, npm; I did not confirm its licence line) · makes agents answer in terse "caveman" style and offers a "read less" proxy. Its savings claims are for paid cloud agents.
   Its CLI sends telemetry by default and rewrites config of many agents. **Decision: CLI not installed.** The only part I can honestly measure here is "say less" as a system prompt on the local model; see `docs/BENCHMARKS.md` (token measurement section). The proxy savings cannot be measured without a paid API.

7. **ECC** (`ecc-universal@2.2.3`, MIT) · a plug-in bundle for Claude Code (hooks, commands). Installing it writes into Claude config. If you adopt it, use the minimal profile: `npx ecc-universal@2.2.3 install --profile minimal --target claude`.
   **Decision: not part of this local platform** (it extends Claude Code, not Aider/Ollama). Optional for your Claude Code use.

8. **shadcn/ui and its MCP server** · React component source you copy into a project; the MCP lets an agent browse/add components. **Web-UI projects only, not part of this platform.** I hand-wrote tiny shadcn-style primitives instead of running its CLI. I have not re-checked its licence this session, so I make no claim.

## Runtime
- **Ollama 0.40.16** (MIT, official installer already on the machine) chosen. Env: flash attention on, KV cache q8_0, 1 model loaded at a time, 1 parallel request, keep-alive 10 min. Newer release 0.40.22 exists; not updated (update only after reading release notes: `scripts\update.ps1`).
- **llama.cpp directly:** not compared. I did not measure it, so I make no claim that it is faster. Ollama already bundles llama.cpp.

## Models (all pinned by digest in `config/models.json`)
| Role | Model | Licence | Note |
|---|---|---|---|
| autocomplete | qwen2.5-coder:1.5b | Apache-2.0 | |
| chat/edit | qwen2.5-coder:7b | Apache-2.0 | measured (see BENCHMARKS) |
| strong | qwen2.5-coder:14b | Apache-2.0 | ~9 GB; **not downloaded yet** |
| embeddings | nomic-embed-text | Apache-2.0 (verify) | **not downloaded yet** |
`qwen2.5-coder:3b` is deliberately skipped: it carries the Qwen Research (non-commercial) licence.
Bigger candidates that do **not** fit 15 GB RAM: Qwen3-Coder-30B-A3B (19 GB), Devstral Small 2 24B (15 GB). Good targets for a 32 GB machine.

## Agent harness
Chosen: **Aider 0.86.2 (Apache-2.0)** as the terminal agent, **Continue (VS Code, Apache-2.0)** as the editor integration.
Only Aider was tested hands-on here. For the others (OpenCode, Cline, Goose, OpenHands, OpenJarvis) I did **not** run them; the choice rests on design fit:
- Aider works with small local models because it uses plain text edit formats (no reliable tool calling needed), has a repo map, auto-runs tests, and commits to git. Tool-calling agents (Cline, OpenHands, OpenCode, Goose) depend on the model emitting valid tool calls, which 7B CPU models do unreliably.
- Continue has a first-class Ollama provider and supports autocomplete, chat and embeddings in one config (`config/continue-config.yaml`).

## Safety (what is and is not protected)
Implemented in `tools/agent.py`: throwaway git worktree + branch, checkpoint commits before/after, scrubbed environment (no secrets, sandbox HOME), dead proxy so local-model runs cannot reach the internet, secret scan of the diff, shell suggestions/URL fetching off.
**This is a guard rail, not an OS sandbox.** Windows 11 Home has no Windows Sandbox and Docker is not installed. A hostile model could still run commands your user can run via the test command. Only give it test commands you trust.

## OpenJarvis result
Tested 2026-12-15 in its own venv (`ai\venv-jarvis`, `pip install openjarvis==1.0.4`, official PyPI package, no install script run).
- Installs cleanly on Windows with no Rust or MSVC needed for the package itself: `import openjarvis` works and `jarvis --help` lists its commands (ask, chat, agents, bench, channels, config and others).
- It bundles an analytics client (posthog is a dependency). I did not check what it sends or its default setting; set the analytics option off in its config before first use and treat that as unverified.
- NOT measured: I did not run it against Ollama, so I make no speed or quality claim. Running it alongside the benchmarks would have distorted their timings.
- Decision stands: it is a general assistant framework with its own agents and channels, not a coding-first harness. Aider stays the coding agent. Use `jarvis ask` or `jarvis bench` only if you want to explore it.
