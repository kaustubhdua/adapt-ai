# Deploying the UI on Vercel

Status: **configured, not yet deployed.** The build, the Connect screen and the engine's remote-access rules are tested; a real Vercel deployment talking to a real tunnel has not been done (it needs the owner's Vercel account, and starting the tunnel puts the engine on the internet, so the owner does that step).

## What runs where

- **Vercel:** the static UI only (`ui/`, built by Vite). It has no server code, no environment variables and no secrets. The page asks for the engine address and the remote token at run time and keeps them in that browser only.
- **Your PC (or a server):** the engine (`tools/server.py`), gateway, Ollama and the agents. See `docs/HOSTING.md` and `docs/SECURITY-ARCHITECTURE.md`.

## Steps

1. In Vercel, import the GitHub repository and set **Root Directory** to `coding-platform/ui`. `ui/vercel.json` sets the framework (Vite), `npm ci`, `npm run build`, the `dist` output and security headers (no framing, no referrer, `connect-src 'self' https:` so the page can reach only HTTPS engines).
2. Deploy. Production and preview deployments are the same static build; there is nothing environment-specific to set.
3. On the PC that runs the engine (PowerShell, project folder):
   - `scripts\remote.ps1 -Origin https://<your-app>.vercel.app` (add each preview URL you want to use the same way)
   - `scripts\remote.ps1 -Tunnel` and copy the address it prints
   - `scripts\remote.ps1 -AddDevice <name>` for each browser or device you will use (its token goes to the clipboard; only a hash is kept). `-CopyToken` still works for the single default token.
4. Open the Vercel URL, paste the address and token into **Connect to your engine**.
5. Check: the sidebar shows the engine host; `scripts\remote.ps1 -Status` shows the tunnel running.

## Verification in CI

The `coding-platform` GitHub workflow builds the UI and checks `ui/vercel.json` on every push.

## Known limits

- A quick tunnel's address changes on every start; you reconnect each time. A named Cloudflare tunnel gives a fixed address and lets Cloudflare Access put a login in front.
- No user accounts yet: each device has its own token, which you can revoke (`-RevokeDevice`). Remote clients are rate limited.
