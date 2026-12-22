"""Hybrid router: decide local-fast / local-strong / cloud for a task.

Cloud is only chosen when ALL of these hold:
  * the task looks hard (or the caller passed --hard / --cloud)
  * AI_ALLOW_CLOUD=1
  * AI_CLOUD_MODEL is set (a litellm model name, e.g. "openrouter/<model>")
  * the matching provider key exists in the environment
The key is only *checked* here; it is never read into a file or printed.
"""
import os
import re

from common import load_config, installed_models, has_model


def provider_of(model):
    return model.split("/", 1)[0].lower() if "/" in model else ""


def cloud_status(env=None, cfg=None):
    """Return (ready: bool, model: str, why: str)."""
    env = os.environ if env is None else env
    cfg = cfg or load_config()
    if env.get("AI_ALLOW_CLOUD") != "1":
        return False, "", "AI_ALLOW_CLOUD is not 1 (cloud disabled)"
    model = env.get("AI_CLOUD_MODEL", "").strip()
    if not model:
        return False, "", "AI_CLOUD_MODEL not set"
    prov = provider_of(model)
    key_var = cfg["cloud"]["key_env_by_provider"].get(prov)
    if not key_var:
        return False, model, f"unknown provider '{prov}' (add it to config/models.json)"
    if not env.get(key_var):
        return False, model, f"{key_var} is not set in the environment"
    return True, model, "ok"


def cloud_env_vars(model, cfg=None):
    """Names of env vars that may be forwarded to the agent for this cloud model."""
    cfg = cfg or load_config()
    prov = provider_of(model)
    names = []
    k = cfg["cloud"]["key_env_by_provider"].get(prov)
    if k:
        names.append(k)
    names += cfg["cloud"].get("extra_env_by_provider", {}).get(prov, [])
    return names


def difficulty(prompt, n_files=0, cfg=None):
    cfg = cfg or load_config()
    r = cfg["router"]
    score, reasons = 0, []
    low = prompt.lower()
    hits = [k for k in r["hard_keywords"] if k in low]
    if hits:
        score += 2
        reasons.append("keywords: " + ", ".join(hits[:3]))
    if len(prompt) > r["hard_prompt_chars"]:
        score += 1
        reasons.append(f"long prompt ({len(prompt)} chars)")
    if n_files >= r["hard_file_count"]:
        score += 2
        reasons.append(f"{n_files} files involved")
    if re.search(r"\b(and then|step \d|first,.*then)\b", low):
        score += 1
        reasons.append("multi-step wording")
    return score, reasons


def route(prompt, n_files=0, hard=False, force_cloud=False, force_model=None,
          env=None, cfg=None, installed=None):
    cfg = cfg or load_config()
    installed = installed if installed is not None else installed_models(cfg)
    roles = cfg["roles"]
    if force_model:
        return {"tier": "forced", "model": force_model, "cloud": False,
                "reason": "model chosen explicitly"}
    score, reasons = difficulty(prompt, n_files, cfg)
    is_hard = hard or force_cloud or score >= 2
    ready, cmodel, why = cloud_status(env, cfg)
    if is_hard and ready:
        return {"tier": "cloud", "model": cmodel, "cloud": True,
                "reason": "hard task -> cloud (" + ("; ".join(reasons) or "requested") + ")"}
    strong_ok = has_model(roles["strong"], installed)
    if is_hard and strong_ok:
        note = "" if not (hard or force_cloud) or ready else f" (cloud unavailable: {why})"
        return {"tier": "local-strong", "model": roles["strong"], "cloud": False,
                "reason": "hard task -> strong local" + note}
    if has_model(roles["fast"], installed):
        note = ""
        if is_hard:
            note = f" (hard task, but no stronger option: strong model missing, cloud: {why})"
        return {"tier": "local-fast", "model": roles["fast"], "cloud": False,
                "reason": "default local" + note}
    # last resort: any installed qwen coder, else first installed model
    for name in installed:
        if "coder" in name:
            return {"tier": "local-fallback", "model": name, "cloud": False,
                    "reason": "configured models missing; using " + name}
    first = next(iter(installed), None)
    return {"tier": "none" if not first else "local-fallback", "model": first or "",
            "cloud": False, "reason": "no suitable model installed"}


if __name__ == "__main__":
    import json
    import sys
    p = " ".join(sys.argv[1:]) or "write a function"
    print(json.dumps(route(p), indent=2))
