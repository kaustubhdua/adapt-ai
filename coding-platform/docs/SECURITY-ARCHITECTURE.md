# Security architecture

This platform runs coding agents that execute code on the machine that hosts the engine. Treat access to the engine as access to that machine. Updated 2026-12-22.

## In place (tested by automated tests unless noted)

- **Loopback by default.** The engine and gateway bind to 127.0.0.1. The Host header must be `127.0.0.1:<port>` or `localhost:<port>`, so DNS-rebinding pages are refused.
- **Per-start local token.** The local page carries a token created at each engine start; every `/api` call needs it.
- **Remote access is opt-in.** Only origins listed in `ai/run/remote.json` (written by `scripts/remote.ps1`) are allowed, with CORS limited to them. They need a remote token: one per device (`scripts\remote.ps1 -AddDevice <name>`, revoke with `-RevokeDevice`), stored only as a SHA-256 hash and compared in constant time; the older single token file still works as device "default". The local token is refused from a remote origin and the remote token is refused locally.
- **Tunnel requests are never local.** A request carrying proxy headers (`Cf-Ray`, `Cf-Connecting-Ip`, `X-Forwarded-For`, `Forwarded`) never receives the local page or the local token, and needs an allowed origin plus the remote token.
- **Repo path checks.** `safe_repo` refuses the home folder and credentials or app-data folders, and requires a git repo with commits.
- **Isolated work.** Agents work in throwaway git worktrees on their own branches, with checkpoints before and after; the owner's branch is never changed by the platform.
- **Scrubbed environment for single-agent runs, auto mode and the orchestrator.** Only the variables a run needs are passed; outbound network is blocked with a dead proxy (the local gateway is exempt). `tools/agent.py` also scans the diff for key-like strings.
- **Secrets outside git.** Keys live in environment variables (`scripts/add-key.ps1`, hidden input); `ai/` (tokens, logs, evidence, models) is git-ignored; the code search index skips secret-looking files.
- **Rate limits for remote clients.** Per device and client address: 240 API calls a minute, and 10 a minute for calls that start agents (`KD_REMOTE_RATE`, `KD_REMOTE_TASK_RATE`); over the limit the engine answers 429 with Retry-After.
- **Process cleanup.** Timeouts kill the whole process tree; agent output goes to a file, so a leftover child cannot block the runner.
- **Audit log.** Mutating calls and refused requests (401, 403, 429) are recorded in the task store with who (local, or the device name), client address, action and result; request bodies and tokens are never stored. Shown under Settings, Recent activity (`/api/audit`).
- **Terminal is local only and guarded.** `/api/terminal` (`tools/terminal.py`) runs one command inside a validated repository with a time limit (120 s default, 900 s max) and a process-tree kill, in the scrubbed environment. Commands that could print secrets (environment dumps, `.env`, key files, credential stores, the engine's own token files) are refused; destructive ones (recursive deletes, force-push, hard reset, git clean, disk formatting, shutdown) need an explicit confirmation. Refused from a remote origin or through the tunnel. The deny list is a guard rail against mistakes, not a sandbox: anything the user can type in their own shell, this can run.
- **Devices managed only locally.** Adding or revoking a device (`/api/devices`) is refused from a remote origin or through the tunnel; a new device token is shown once and only its hash is kept.
- **Third-party analytics off.** OpenJarvis analytics and telemetry are written off in its config.

## Gaps (not done; do not expose the engine to others until these are)

- No user accounts or sessions: a device token is the only identity.
- No OS sandbox or container: agents run with the Windows user's rights. Worktrees limit what they are pointed at, not what they can reach.
- Command allow-lists and confirmation for destructive commands exist only where an agent provides them.
- Provider keys are plain environment variables, not encrypted at rest.
- Agents started by the agent bench get a private HOME and config but otherwise inherit the engine's environment. Single-agent runs (`tools/agent.py`), auto mode (`tools/auto.py`) and the orchestrator get the scrubbed environment.

Recommended before regular remote use: a named Cloudflare tunnel with Cloudflare Access login in front of the engine.
