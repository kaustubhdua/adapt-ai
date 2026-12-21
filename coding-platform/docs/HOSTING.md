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
   The address setting and the allowed-site check are built (below). Still recommended before regular use: a named Cloudflare tunnel with Cloudflare Access login in front, so a leaked token alone is not enough. That needs your Cloudflare account.
2. **Everything on one rented server (Linux, Docker).** Simplest to reason about. The PowerShell scripts would need Linux equivalents, and the server needs enough RAM for the model, or hosted model keys instead of Ollama.
3. **Keep it local.** This is what it was built for: nothing is exposed, and the logon task starts it.

## Built so far (option 1)

- `scripts\remote.ps1 -Origin https://<your-app>.vercel.app` allows your site and makes a long remote token (`-CopyToken` puts it on the clipboard; it is never printed).
- `scripts\remote.ps1 -Tunnel` starts a Cloudflare quick tunnel (cloudflared 2026.12.2 from GitHub, sha256 checked) and prints the address. **You run this yourself**: it puts your engine on the internet.
- The engine, tested with unit tests and by hand on 2026-12-21: remote access is off until a site is allowed; requests that came through the tunnel never get the local page or the local token; remote API calls need the allowed site **and** the remote token; the local token is refused from the remote site and the remote token is refused locally.
- The hosted UI shows a Connect screen and keeps the address and token in that browser only.
- `ui/vercel.json`: in Vercel, import the repository and set the root directory to `coding-platform/ui`.
- Not yet done end to end: a real request from a deployed Vercel page through a running tunnel.

## What the agents need wherever they run

A model that can drive them. On this laptop only Aider edits code reliably with the local 7B (`docs/AGENT-BENCH.md`). Online, with no local model at all, every agent depends on hosted model keys (`scripts\add-key.ps1`, `docs/PROVIDERS.md`).

## Decision

Option 1 (UI on Vercel, engine on this PC), chosen by the owner on 2026-12-21.
