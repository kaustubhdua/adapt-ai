"""Model registry: which models each usable provider really serves, and what each one was measured to do here.

  python tools/model_registry.py list [--json]                 # usable providers and their models (no inference)
  python tools/model_registry.py probe <provider:model> [...]  # real calls: a reply, a native tool call; records evidence
  python tools/model_registry.py status [--json]               # recorded evidence

A probe makes three real requests straight to the provider (not through the gateway, so the gateway's tool-call
repair cannot hide a model that prints tool calls as text):
  1. inference  "Reply with the single word OK."   -> ok, latency, tokens/second when the provider reports usage
  2. tool call  one offered function                -> native structured tool_calls, text that the gateway can repair, or none
  3. context    Ollama only: context length and capabilities from /api/show
Evidence is written to <AI_HOME>/run/models.json (never committed). Nothing is claimed for a model without a probe.
"""
import argparse, json, os, re, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import AI_HOME  # noqa: E402
import gateway as G  # noqa: E402

ROOT = os.path.dirname(HERE)
EVIDENCE = os.path.join(AI_HOME, "run", "models.json")
TOOL = [{"type": "function", "function": {"name": "write_file", "description": "Write a file",
         "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                        "required": ["path", "content"]}}}]


def pool():
    cfg = json.load(open(os.path.join(ROOT, "config", "providers.json"), encoding="utf-8"))
    return G.Pool(cfg, state_path=os.path.join(AI_HOME, "run", "model-registry-state.json"))


def _post(pl, p, payload, timeout):
    req = urllib.request.Request(pl.url(p) + "/chat/completions", data=json.dumps(payload).encode(), headers=G._headers(pl, p), method="POST")
    t0 = time.time()
    with G._opener(req.full_url).open(req, timeout=timeout) as r:
        body = json.load(r)
    return body, time.time() - t0


def _ollama_show(model):
    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/show", data=json.dumps({"model": model}).encode(), method="POST")
        d = json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30))
    except Exception:
        return {}
    ctx = next((v for k, v in (d.get("model_info") or {}).items() if k.endswith(".context_length")), None)
    return {"capabilities": d.get("capabilities") or [], "trained_context": ctx,
            "parameter_size": (d.get("details") or {}).get("parameter_size"), "quantization": (d.get("details") or {}).get("quantization_level")}


def list_models():
    pl = pool()
    out = []
    for p in pl.providers():
        if not pl.usable(p):
            out.append({"provider": p["name"], "usable": False, "why": f"no {p.get('key_env')} set" if p.get("key_env") else "not usable"})
            continue
        ids = G.list_models(pl, p)
        out.append({"provider": p["name"], "usable": True, "local": bool(p.get("local")), "trains_on_prompts": bool(p.get("trains_on_prompts")),
                    "models": ids, "preferred": pl.choose_model(p, ids)})
    return out


def probe(target, timeout=900):
    name, model = target.split(":", 1)
    pl = pool()
    p = next((x for x in pl.providers() if x["name"] == name), None)
    if not p:
        raise SystemExit(f"unknown provider {name}")
    if not pl.usable(p):
        raise SystemExit(f"provider {name} is not usable here (no key)")
    rec = {"provider": name, "model": model, "date": time.strftime("%Y-%m-%d %H:%M"), "local": bool(p.get("local"))}
    try:
        body, secs = _post(pl, p, {"model": model, "messages": [{"role": "user", "content": "Reply with the single word OK."}],
                                   "max_tokens": 8, "temperature": 0}, timeout)
        text = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        u = body.get("usage") or {}
        rec["inference"] = {"ok": bool(re.search(r"\bok\b", text, re.I)), "seconds": round(secs, 1), "reply": text[:40],
                            "prompt_tokens": u.get("prompt_tokens"), "completion_tokens": u.get("completion_tokens")}
    except Exception as e:
        rec["inference"] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
    try:
        body, secs = _post(pl, p, {"model": model, "temperature": 0, "tools": TOOL, "messages": [
            {"role": "user", "content": "Create hello.txt containing the word hi. Use the write_file tool."}]}, timeout)
        msg = ((body.get("choices") or [{}])[0].get("message") or {})
        if msg.get("tool_calls"):
            mode = "native"
        else:
            mode = "text (repaired by the gateway)" if G.recover_tool_calls(body, TOOL) else "none"
        rec["tool_calls"] = {"mode": mode, "seconds": round(secs, 1)}
    except Exception as e:
        rec["tool_calls"] = {"mode": "error", "error": f"{type(e).__name__}: {e}"[:200]}
    if p.get("local"):
        rec["ollama"] = _ollama_show(model)
        rec["serving_context"] = int(os.environ.get("OLLAMA_CONTEXT_LENGTH", "16384"))
    ev = _load()
    ev[target] = rec
    os.makedirs(os.path.dirname(EVIDENCE), exist_ok=True)
    json.dump(ev, open(EVIDENCE, "w", encoding="utf-8"), indent=1)
    return rec


def _load():
    try:
        return json.load(open(EVIDENCE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def status():
    """Recorded probes, with a plain verdict per model (never claimed without a probe)."""
    rows = []
    for target, r in sorted(_load().items()):
        inf, tc = r.get("inference", {}), r.get("tool_calls", {})
        verdict = ("works, native tool calls" if inf.get("ok") and tc.get("mode") == "native" else
                   "works, tool calls only via gateway repair" if inf.get("ok") and tc.get("mode", "").startswith("text") else
                   "works for chat, no tool calls" if inf.get("ok") else "failed inference")
        rows.append(dict(r, target=target, verdict=verdict))
    return rows


def main():
    for st in (sys.stdout, sys.stderr):
        try: st.reconfigure(errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    l = sub.add_parser("list"); l.add_argument("--json", action="store_true")
    pr = sub.add_parser("probe"); pr.add_argument("targets", nargs="+"); pr.add_argument("--timeout", type=int, default=900)
    s = sub.add_parser("status"); s.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.cmd == "list":
        rows = list_models()
        if a.json:
            return print(json.dumps(rows, indent=1))
        for r in rows:
            print(f"{r['provider']:18} {'usable' if r['usable'] else 'no':7} " + (", ".join(r.get("models", [])[:8]) if r["usable"] else r.get("why", "")))
    elif a.cmd == "probe":
        for t in a.targets:
            print(json.dumps(probe(t, a.timeout), indent=1))
    else:
        rows = status()
        if a.json:
            return print(json.dumps(rows, indent=1))
        for r in rows:
            inf = r.get("inference", {})
            print(f"{r['target']:44} {r['verdict']:42} {inf.get('seconds', '-')}s  {r['date']}")


if __name__ == "__main__":
    main()
