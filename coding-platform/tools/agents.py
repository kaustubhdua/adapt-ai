"""Run any installed coding agent against the local gateway (OpenAI-compatible, model 'auto').

  python tools/agents.py list
  python tools/agents.py ask <id> "prompt" [--model auto] [--timeout 600]     # one-shot, prints the reply (wiring test)
  python tools/agents.py run <id> --repo PATH [--model auto] [-- extra args]  # real work in a throwaway git worktree

Every agent gets its own private HOME under <AI_HOME>\\agents\\home\\<id>, so your real configs are never read or
changed. The gateway key is read from <AI_HOME>\\run\\gateway-key.txt and passed by environment only.
This is a guard rail, not an OS sandbox: the agents run with your Windows user's rights (same as Aider).
Agents that talk to web chat sites instead of the gateway (wtagent) are not wired here on purpose.
"""
import argparse, json, os, re, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import AI_HOME  # noqa: E402

ROOT = os.path.dirname(HERE)
AGENTS = os.path.join(AI_HOME, "agents")
NPM = os.path.join(AGENTS, "npm", "node_modules")
HOME_ROOT = None   # agent_registry points this at a scratch folder so status checks never rewrite real agent configs
WRITABLE = False   # set by agents_bench: agents must be allowed to edit files and run commands unattended
PORT = os.environ.get("AI_GATEWAY_PORT", "8787")
BASE = f"http://127.0.0.1:{PORT}/v1"


def registry():
    return {a["id"]: a for a in json.load(open(os.path.join(ROOT, "config", "agents.json"), encoding="utf-8"))["agents"]}


def gw_key():
    p = os.path.join(AI_HOME, "run", "gateway-key.txt")
    if not os.path.exists(p):
        sys.exit("gateway has no key file yet: start it with scripts\\ai.ps1 gateway")
    return open(p).read().strip()


def npm_entry(pkg, binname):
    pj = json.load(open(os.path.join(NPM, *pkg.split("/"), "package.json"), encoding="utf-8"))
    b = pj["bin"]
    rel = b if isinstance(b, str) else b[binname] if binname in b else next(iter(b.values()))
    return os.path.join(NPM, *pkg.split("/"), *rel.split("/"))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8").write(text)
    return path


def mcp_servers():
    """Servers from config/mcp.json for the agents that can take MCP config. playwright is on by default, figma (remote, needs the
    owner's OAuth sign-in) only when KD_FIGMA_SIGNED_IN=1; KD_NO_MCP=1 switches everything off (the bench does that: 25 tool
    schemas swamp a small local model)."""
    if os.environ.get("KD_NO_MCP") == "1":
        return {}
    try:
        cfg = json.load(open(os.path.join(ROOT, "config", "mcp.json"), encoding="utf-8"))["servers"]
    except Exception:
        return {}
    out = {}
    for name, d in cfg.items():
        if name == "figma" and os.environ.get("KD_FIGMA_SIGNED_IN") != "1":
            continue
        out[name] = {"url": d["url"]} if d.get("type") == "remote" else {"command": d["command"], "args": d.get("args", [])}
    return out


# Interactive sessions (no prompt) get this core set; a prompt gets the skills tools/auto.py picks for it.
CORE_SKILLS = ["superpowers:systematic-debugging", "superpowers:test-driven-development", "superpowers:verification-before-completion",
               "superpowers:writing-plans", "engineering:code-review", "engineering:testing-strategy", "engineering:documentation",
               "backend-design:think-before-coding", "backend-design:security-discipline", "zizi-skills:code-quality",
               "frontend-design:frontend-design", "taste-skill:design-taste-frontend", "impeccable:impeccable", "emil:emil-design-eng"]


def _skill_slug(sid):
    return re.sub(r"[^a-z0-9]+", "-", sid.lower()).strip("-")[:64]


def export_skills(home, prompt):
    """Copy the matching skills (SKILL.md + its .md references only, never scripts) into <home>/skills for agents that read
    Agent Skills folders (OpenCode, Kilo). Returns the folder, or None when switched off (KD_NO_SKILLS=1) or nothing matched."""
    if os.environ.get("KD_NO_SKILLS") == "1":
        return None
    sys.path.insert(0, HERE)
    import skills as S
    ids = []
    if prompt:
        try:
            import auto
            ids = [s["id"] for s in auto.plan(prompt)["skills"]]
        except Exception:
            ids = []
    else:
        ids = CORE_SKILLS
    dest = os.path.join(home, "skills")
    shutil.rmtree(dest, ignore_errors=True)
    n = 0
    for sid in ids:
        try:
            s = S.resolve(sid)
        except KeyError:
            continue
        slug, src = _skill_slug(s["id"]), os.path.dirname(s["path"])
        text = open(s["path"], encoding="utf-8", errors="replace").read()
        body = text.split("---", 2)[2] if text.startswith("---") and text.count("---") >= 2 else text
        desc = (s.get("description") or s["name"]).replace("\n", " ").replace('"', "'")[:900]
        write(os.path.join(dest, slug, "SKILL.md"), f'---\nname: {slug}\ndescription: "{desc}"\n---\n{body.lstrip()}')
        for ref in s.get("references") or []:
            rp = os.path.join(src, ref)
            if ref.endswith(".md") and os.path.isfile(rp):
                write(os.path.join(dest, slug, ref), open(rp, encoding="utf-8", errors="replace").read())
        n += 1
    return dest if n else None


def opencode_style_cfg(home, model="auto", prompt=None):
    local = model.startswith(("local", "local-ollama")) or model == "local"
    mid = model if model != "auto" else "auto"
    cfg = {"$schema": "https://opencode.ai/config.json", "model": f"gateway/{mid}", "autoupdate": False, "share": "disabled",
           "provider": {"gateway": {"npm": "@ai-sdk/openai-compatible", "name": "Local gateway",
                                    "options": {"baseURL": BASE, "apiKey": "{env:KD_GATEWAY_KEY}"},
                                    # local Ollama runs with a 16k context (scripts/lib.ps1); hosted models get room for heavy work
                                    "models": {mid: {"name": f"{mid} (gateway)", "tool_call": True,
                                                     "limit": {"context": 16384 if local else 131072, "output": 4096 if local else 16384}}}}}}
    sk = export_skills(home, prompt)
    if sk:
        cfg["skills"] = [sk]
    m = mcp_servers()
    if m:
        cfg["mcp"] = {n: ({"type": "remote", "url": d["url"], "enabled": True} if "url" in d else
                          {"type": "local", "command": [d["command"], *d["args"]], "enabled": True}) for n, d in m.items()}
    return write(os.path.join(home, "opencode.jsonc"), json.dumps(cfg, indent=1))


def _winhome(home):
    """Redirect the Windows per-user dirs so tools never touch C:\\Users\\<you>\\AppData."""
    r = {"APPDATA": os.path.join(home, "AppData", "Roaming"), "LOCALAPPDATA": os.path.join(home, "AppData", "Local"),
         "TEMP": os.path.join(home, "tmp"), "TMP": os.path.join(home, "tmp")}
    for v in r.values():
        os.makedirs(v, exist_ok=True)
    return r


def _glob1(root, name):
    for d, _, fs in os.walk(root):
        if name in fs:
            return os.path.join(d, name)
    return os.path.join(root, name)


def build(aid, model, prompt):
    """returns (argv, extra_env). prompt=None means interactive."""
    home = os.path.join(HOME_ROOT or os.path.join(AGENTS, "home"), aid)
    os.makedirs(home, exist_ok=True)
    key = gw_key()
    env = {"KD_GATEWAY_KEY": key, "OPENAI_API_KEY": key, "OPENAI_BASE_URL": BASE, "OPENAI_API_BASE": BASE,
           "OPENAI_MODEL": model, "HOME": home, "USERPROFILE": home, "XDG_DATA_HOME": os.path.join(home, "data"),
           "XDG_CONFIG_HOME": os.path.join(home, "cfg"), "XDG_CACHE_HOME": os.path.join(home, "cache"),
           "XDG_STATE_HOME": os.path.join(home, "state"), "DO_NOT_TRACK": "1", "NO_UPDATE_NOTIFIER": "1",
           "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    _pn = os.path.join(AI_HOME, "tools", "node-v24.24.0-win-x64", "node.exe")   # portable Node from nodejs.org (hash-checked); openclaude needs >=24.22.1
    node = _pn if os.path.exists(_pn) else (shutil.which("node") or "node")
    if aid in ("opencode", "kilo"):
        cfgp = opencode_style_cfg(home, model, prompt)
        env.update({"OPENCODE_CONFIG": cfgp, "KILO_CONFIG": cfgp})
        if aid == "opencode":
            exe = [os.path.join(NPM, "opencode-windows-x64", "bin", "opencode.exe")]
        else:
            exe = [npm_entry("@kilocode/cli", "kilo")]
            if open(exe[0], "rb").read(40).startswith(b"#!/usr/bin/env node") or exe[0].endswith((".js", ".mjs", ".cjs")):
                exe = [node] + exe
        gm = f"gateway/{model}"
        argv = exe + (["run", "-m", gm, prompt] if prompt else ["-m", gm])
    elif aid == "qwen":
        qs = {"security": {"auth": {"selectedType": "openai"}}}
        if mcp_servers():
            qs["mcpServers"] = {n: ({"httpUrl": d["url"]} if "url" in d else d) for n, d in mcp_servers().items()}
        write(os.path.join(home, ".qwen", "settings.json"), json.dumps(qs))
        argv = [node, npm_entry("@qwen-code/qwen-code", "qwen"), "-m", model] + (["--yolo"] if WRITABLE else []) + ([prompt] if prompt else [])
    elif aid == "codex":
        ch = os.path.join(home, ".codex")
        write(os.path.join(ch, "config.toml"),
              f'model = "{model}"\nmodel_provider = "gateway"\napproval_policy = "never"\n\n[model_providers.gateway]\nname = "gateway"\n'
              f'base_url = "{BASE}"\nenv_key = "KD_GATEWAY_KEY"\nwire_api = "responses"\n' +
              "".join(f'\n[mcp_servers.{n}]\n' + (f'url = {json.dumps(d["url"])}\n' if "url" in d else f'command = {json.dumps(d["command"])}\nargs = {json.dumps(d["args"])}\n')
                      for n, d in mcp_servers().items()))
        env["CODEX_HOME"] = ch
        argv = [node, npm_entry("@openai/codex", "codex")] + (["exec", "--skip-git-repo-check", "-s", "workspace-write" if WRITABLE else "read-only", prompt] if prompt else [])
    elif aid == "pi":
        ad = os.path.join(home, "pi-agent")
        write(os.path.join(ad, "models.json"), json.dumps({"providers": {"gateway": {
            "baseUrl": BASE, "api": "openai-completions", "apiKey": key, "models": [{"id": model}]}}}, indent=1))
        env.update({"PI_CODING_AGENT_DIR": ad, "PI_OFFLINE": "1"})
        argv = [node, npm_entry("@earendil-works/pi-coding-agent", "pi"), "--provider", "gateway", "--model", model] + (["-p", prompt] if prompt else [])
    elif aid == "continue-cli":
        cfgp = write(os.path.join(home, "config.yaml"),
                     f"name: gateway\nversion: 1.0.0\nschema: v1\nmodels:\n  - name: gateway\n    provider: openai\n    model: {model}\n"
                     f"    apiBase: {BASE}\n    apiKey: {key}\n    roles: [chat, edit, apply]\n" +
                     ("mcpServers:\n" + "".join(f"  - name: {n}\n    command: {json.dumps(d['command'])}\n    args: {json.dumps(d['args'])}\n"
                                                for n, d in mcp_servers().items() if "command" in d) if mcp_servers() else ""))
        argv = [node, npm_entry("@continuedev/cli", "cn"), "--config", cfgp] + (["--auto"] if WRITABLE else []) + (["-p", prompt] if prompt else [])
    elif aid == "cline":
        cdir = os.path.join(home, ".cline")
        ent = npm_entry("cline", "cline")
        if ent.endswith((".js", ".mjs", ".cjs")) or open(ent, "rb").read(40).startswith(b"#!/usr/bin/env node"):
            base = [node, ent]
        else:
            base = [ent]
        subprocess.run(base + ["auth", "-p", "openai", "-k", key, "-m", model, "-b", BASE, "--config", cdir],
                       env={**os.environ, **env}, capture_output=True, text=True, timeout=120)
        argv = base + ["--config", cdir, "-P", "openai", "-m", model] + ([prompt] if prompt else [])
    elif aid == "mercury":
        # first run (installed by `npm i mercury-tech-cli`, then any launch) unpacks in TEMP and installs under LOCALAPPDATA: all kept on D:.
        # Mercury needs Node 26.14+; official nodejs.org v26.15.0 zip (sha256 checked) lives in ai\tools.
        env.update(_winhome(home))
        env.update({"MERCURY_HOME": os.path.join(home, ".mercury"), "MERCURY_COMPAT_BASE_URL": BASE, "MERCURY_COMPAT_API_KEY": key,
                    "MERCURY_COMPAT_MODELS": model, "MERCURY_COMPAT_LABEL": "gateway",
                    "MERCURY_NODE": os.path.join(AI_HOME, "tools", "node-v26.15.0-win-x64", "node.exe")})
        shim = os.path.join(home, "AppData", "Local", "Mercury", "bin", "mercury.cmd")
        base = [shim] if os.path.exists(shim) else [node, npm_entry("mercury-tech-cli", "mercury")]
        argv = base + (["run", "--model", model, prompt] if prompt else ["--model", model])
    elif aid == "openclaude":
        env.update({"CLAUDE_CODE_USE_OPENAI": "1"})
        mc = write(os.path.join(home, "mcp.json"), json.dumps({"mcpServers": {n: ({"type": "http", "url": d["url"]} if "url" in d else d) for n, d in mcp_servers().items()}})) if mcp_servers() else None
        argv = [node, npm_entry("@twigpine/openclaude", "openclaude")] + (["--mcp-config", mc] if mc else []) + (["--dangerously-skip-permissions"] if WRITABLE else []) + (["-p", prompt] if prompt else [])
    elif aid == "mini-swe-agent":
        exe = os.path.join(AGENTS, "venv-mini-swe-agent", "Scripts")
        if prompt:   # one-shot: the plain DefaultAgent runner; `mini` needs a real Windows console (prompt_toolkit) and fails on a pipe
            argv = [os.path.join(exe, "python.exe"), "-m", "minisweagent.run.hello_world", "-t", prompt, "-m", "openai/" + model]
            env.update({"MSWEA_CONFIGURED": "true", "MSWEA_COST_TRACKING": "ignore_errors"})
        else:
            argv = [os.path.join(exe, "mini.exe"), "-m", "openai/" + model]
    elif aid == "mistral-vibe":
        vh = os.path.join(home, ".vibe")
        write(os.path.join(vh, "config.toml"),
              'active_model = "gw"\nenable_telemetry = false\nenable_update_checks = false\nenable_auto_update = false\n'
              'enable_model_catalog = false\nenable_builtin_models = false\n\n[[providers]]\nname = "gateway"\n'
              f'api_base = "{BASE}"\napi_key_env_var = "KD_GATEWAY_KEY"\napi_style = "openai"\nbackend = "generic"\n\n'
              f'[[models]]\nname = "{model}"\nprovider = "gateway"\nalias = "gw"\ntemperature = 0.2\n' +
              "".join(f'\n[[mcp_servers]]\nname = "{n}"\ntransport = "stdio"\ncommand = {json.dumps(d["command"])}\nargs = {json.dumps(d["args"])}\n'
                      for n, d in mcp_servers().items() if "command" in d))
        env["VIBE_HOME"] = vh
        argv = [os.path.join(AGENTS, "venv-mistral-vibe", "Scripts", "vibe.exe")] + (["-p", prompt] if prompt else [])
    elif aid == "hermes":
        hh = os.path.join(home, ".hermes")
        write(os.path.join(hh, "config.yaml"),
              f"model:\n  default: {model}\n  provider: custom\n  base_url: {BASE}\n  api_key: {key}\n" +
              ("mcp_servers:\n" + "".join(f"  {n}:\n    command: {json.dumps(d['command'])}\n    args: {json.dumps(d['args'])}\n"
                                         for n, d in mcp_servers().items() if "command" in d) if mcp_servers() else ""))
        env["HERMES_HOME"] = hh
        argv = [os.path.join(AGENTS, "venv-hermes-agent", "Scripts", "hermes.exe")] + (["-z", prompt] if prompt else [])
    elif aid == "openhands":
        if mcp_servers():
            write(os.path.join(home, ".openhands", "mcp.json"), json.dumps({"mcpServers": {n: d for n, d in mcp_servers().items() if "command" in d}}, indent=1))
        argv = [os.path.join(AGENTS, "venv-openhands", "Scripts", "openhands.exe"), "--override-with-envs"] + (["--headless", "-t", prompt] if prompt else [])
        env.update({"LLM_BASE_URL": BASE, "LLM_MODEL": "openai/" + model, "LLM_API_KEY": key})
    elif aid == "crush":
        cdir = os.path.join(home, "cfg", "crush")
        mdl = {"provider": "gateway", "model": model}
        write(os.path.join(cdir, "crush.json"), json.dumps({"$schema": "https://charm.land/crush.json", "providers": {"gateway": {
            "name": "Local gateway", "type": "openai-compat", "base_url": BASE, "api_key": "$KD_GATEWAY_KEY",
            "models": [{"id": model, "name": model, "context_window": 32768, "default_max_tokens": 4096}]}},
            "models": {"large": mdl, "small": mdl},
            "mcp": {n: ({"type": "http", "url": d["url"]} if "url" in d else {"type": "stdio", "command": d["command"], "args": d["args"]}) for n, d in mcp_servers().items()},
            "options": {"disable_metrics": True, "disable_provider_auto_update": True, "data_directory": os.path.join(home, "data", "crush")}}, indent=1))
        env.update(_winhome(home)); env.update({"CRUSH_GLOBAL_CONFIG": cdir, "CRUSH_GLOBAL_DATA": os.path.join(home, "data", "crush"),
                    "CRUSH_DISABLE_METRICS": "1", "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1"})
        argv = [_glob1(os.path.join(AGENTS, "bin", "crush"), "crush.exe")] + (["run", "-y", "-q", prompt] if prompt else ["-y"])
    elif aid == "aichat":
        adir = os.path.join(home, "aichat")
        write(os.path.join(adir, "config.yaml"),
              f"model: gateway:{model}\nsave: false\nstream: false\nclients:\n  - type: openai-compatible\n    name: gateway\n"
              f"    api_base: {BASE}\n    models:\n      - name: {model}\n")
        env.update(_winhome(home)); env.update({"AICHAT_CONFIG_DIR": adir, "GATEWAY_API_KEY": key})
        argv = [os.path.join(AGENTS, "bin", "aichat", "aichat.exe")] + ([prompt] if prompt else [])
    elif aid == "goose":
        env.update(_winhome(home)); env.update({"GOOSE_PATH_ROOT": os.path.join(home, "goose"), "GOOSE_DISABLE_KEYRING": "1",
                    "GOOSE_PROVIDER": "openai", "GOOSE_MODEL": model, "OPENAI_HOST": BASE.rsplit("/v1", 1)[0],
                    "OPENAI_BASE_PATH": "v1/chat/completions", "GOOSE_TELEMETRY_ENABLED": "false"})
        argv = [os.path.join(AGENTS, "bin", "goose", "goose-package", "goose.exe")] + (["run", "--no-session", "-t", prompt] if prompt else ["session"])
    elif aid == "gptme":
        env.update(_winhome(home))
        env["PYTHONPATH"] = os.path.join(HERE, "shims", "gptme")   # works around gptme 0.39.0's fsync on a read-only handle (Windows)
        argv = [os.path.join(AGENTS, "venv-gptme", "Scripts", "gptme.exe"), "--model", "local/" + model, "--non-interactive" if prompt else "-y"] + ([prompt] if prompt else [])
    elif aid == "open-interpreter":
        env.update(_winhome(home))
        argv = [os.path.join(AGENTS, "venv-open-interpreter", "Scripts", "interpreter.exe"), "--api_base", BASE, "--model", "openai/" + model,
                "--context_window", "8192", "--max_tokens", "1024", "-y", "--disable_telemetry"]
        if prompt:
            env["KD_STDIN"] = prompt   # OI 0.4.3 has no one-shot flag: the message is piped on stdin
    elif aid == "smolagents":
        env.update(_winhome(home))
        argv = [os.path.join(AGENTS, "venv-smolagents", "Scripts", "smolagent.exe")] + ([prompt] if prompt else []) + \
               ["--model-type", "OpenAIModel", "--model-id", model, "--api-base", BASE, "--api-key", key, "--tools", "python_interpreter"]
    elif aid == "nanocoder":
        cdir = os.path.join(home, "nanocoder")
        write(os.path.join(cdir, "agents.config.json"), json.dumps({"nanocoder": {"providers": [{
            "name": "gateway", "baseUrl": BASE, "apiKey": "$KD_GATEWAY_KEY", "models": [model]}],
            "mcpServers": [{"name": n, "transport": "stdio", "command": d["command"], "args": d["args"]} for n, d in mcp_servers().items() if "command" in d]}}, indent=1))
        env.update(_winhome(home)); env.update({"NANOCODER_CONFIG_DIR": cdir, "NANOCODER_DATA_DIR": os.path.join(home, "nanocoder-data"),
                    "NANOCODER_LOG_DIR": os.path.join(home, "nanocoder-logs"), "NANOCODER_TRUST_DIRECTORY": "1"})
        argv = [node, npm_entry("@nanocollective/nanocoder", "nanocoder"), "--provider", "gateway", "--model", model] + (["run", prompt] if prompt else [])
    elif aid == "grok-cli":
        env.update(_winhome(home)); env.update({"GROK_API_KEY": key, "GROK_BASE_URL": BASE, "GROK_MODEL": model})
        argv = [node, npm_entry("@vibe-kit/grok-cli", "grok"), "--model", model, "--base-url", BASE] + (["--prompt", prompt] if prompt else [])
    elif aid == "aider":
        argv = [os.path.join(AI_HOME, "venv", "Scripts", "python.exe"), "-m", "aider", "--model", "openai/" + model, "--yes-always", "--no-check-update",
                "--analytics-disable", "--no-show-model-warnings", "--no-pretty", "--map-tokens", "1024"] + (["--message", prompt] if prompt else [])
    else:
        sys.exit(f"'{aid}' is not wired by this launcher (see config/agents.json for why)")
    return argv, env


class _Done:
    def __init__(self, rc, out, err): self.returncode, self.stdout, self.stderr = rc, out, err


def run_cmd(argv, cwd, env, timeout):
    """Run one non-interactive agent call; KD_STDIN (set by a builder) is piped on stdin, else stdin is closed.
    On timeout the whole process tree is killed (agents spawn children) and TimeoutExpired is raised."""
    env = dict(env)
    data = env.pop("KD_STDIN", None)
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    try:
        out, err = p.communicate(data, timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        try: p.communicate(timeout=10)
        except Exception: pass
        raise
    return _Done(p.returncode, out, err)


def main():
    for st in (sys.stdout, sys.stderr):
        try: st.reconfigure(errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a1 = sub.add_parser("ask"); a1.add_argument("id"); a1.add_argument("prompt"); a1.add_argument("--model", default="auto")
    a1.add_argument("--timeout", type=int, default=600); a1.add_argument("--cwd")
    a2 = sub.add_parser("run"); a2.add_argument("id"); a2.add_argument("--repo", required=True); a2.add_argument("--model", default="auto")
    a2.add_argument("rest", nargs="*")
    a = ap.parse_args()
    reg = registry()
    if a.cmd == "list":
        for i, d in reg.items():
            print(f"{i:16} {d['name']:20} {str(d.get('version', '')):9} {d['wired'][:70]}")
        return
    if a.id not in reg:
        sys.exit("unknown agent: " + a.id)
    if a.cmd == "ask":
        argv, extra = build(a.id, a.model, a.prompt)
        cwd = a.cwd or os.path.join(AGENTS, "work-" + a.id)
        os.makedirs(cwd, exist_ok=True)
        env = dict(os.environ); env.update(extra)
        t0 = time.time()
        try:
            r = run_cmd(argv, cwd, env, a.timeout)
            print((r.stdout or "")[-3000:]); print((r.stderr or "")[-1200:], file=sys.stderr)
            print(f"[{a.id}] exit={r.returncode} seconds={time.time() - t0:.0f}")
        except subprocess.TimeoutExpired:
            print(f"[{a.id}] TIMEOUT after {a.timeout}s")
        return
    # run: real work, always in a throwaway worktree with checkpoints
    import agent as A
    repo = A.validate_repo(a.repo)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    branch = f"ai/{a.id}-{stamp}"
    wt = os.path.join(AI_HOME, "workspaces", f"{os.path.basename(repo)}-{a.id}-{stamp}")
    A.git("worktree", "add", "-b", branch, wt, "HEAD", cwd=repo)
    before = A.git("rev-parse", "HEAD", cwd=wt)
    argv, extra = build(a.id, a.model, None)
    env = dict(os.environ); env.update(extra)
    print(f"agent {a.id} in worktree {wt} (branch {branch}); gateway {BASE}")
    subprocess.run(argv + a.rest, cwd=wt, env=env)
    A.git("add", "-A", cwd=wt, check=False)
    if A.git("status", "--porcelain", cwd=wt, check=False):
        A.git("commit", "-m", f"ai: {a.id} changes", cwd=wt, check=False)
    print(A.git("diff", "--stat", before, "HEAD", cwd=wt, check=False) or "(no changes)")
    print(f"review: git -C \"{repo}\" diff HEAD...{branch}\nmerge : git -C \"{repo}\" merge {branch}")


if __name__ == "__main__":
    main()
