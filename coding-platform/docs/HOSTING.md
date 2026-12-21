# Hosting: what can run on Vercel and what cannot

Written 2026-12-21. Vercel limits from vercel.com/docs/functions/limitations and its Python migration guide, read that day.

## The short answer

Only the **web UI** can live on Vercel. The engine behind it cannot.

| Part | What it does | On Vercel? | Why |
|---|---|---|---|
| UI (`ui/`, React + Vite) | the screens you click | **Yes**, as a static site | a plain `vite build` output |
| UI server (`tools/server.py`) | runs tasks, chat, search, starts agents | **No** | it starts long-running programs (agents, `jarvis serve`), keeps task state in memory and writes git worktrees to disk. A Vercel function runs at most 300 s on Hobby (800 s on Pro), on a read-only disk with 500 MB of scratch in `/tmp` |
| Gateway (`tools/gateway.py`) | rotates model providers | **Not as is** | it is a long-lived server with state (cooldowns, budgets). A serverless rewrite is possible but is new work |
| Ollama + local models | the offline model | **No** | needs a machine with RAM (and ideally a GPU); a 7B model is about 5 GB |
| Coding agents (Aider, OpenCode, ...) | edit code in a repo | **No** | each is a CLI that runs for minutes inside a checked-out repo |

## Three ways to put it online

1. **UI on Vercel, engine on a machine you control (recommended if you want Vercel).**
   The engine runs on your PC or a rented Linux server. A Cloudflare Tunnel (or similar) gives it an HTTPS address. The Vercel UI calls that address.
   Needed first, and not built yet:
   - the UI must take the engine address as a setting instead of assuming the same host;
   - the server must accept that one origin (CORS) instead of loopback only;
   - **real login**. The engine runs code and edits repos, so an exposed engine with today's single shared token would let anyone with the link run commands on that machine. Use a login in front of the tunnel (for example Cloudflare Access) plus per-user tokens.
2. **Everything on one rented server (Linux, Docker).** Simplest to reason about. The PowerShell scripts would need Linux equivalents, and the server needs enough RAM for the model, or hosted model keys instead of Ollama.
3. **Keep it local.** This is what it was built for: nothing is exposed, and the logon task starts it.

## What the agents need wherever they run

A model that can drive them. On this laptop only Aider edits code reliably with the local 7B (`docs/AGENT-BENCH.md`). Online, with no local model at all, every agent depends on hosted model keys (`scripts\add-key.ps1`, `docs/PROVIDERS.md`).

## Decision needed from the owner

Which of the three. Option 1 is the only one that uses Vercel, and its login work comes before anything is exposed.
