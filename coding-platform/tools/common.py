"""Shared helpers (stdlib only so every script runs with the plain venv python)."""
import json
import os
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AI_HOME = os.environ.get("AI_HOME", r"D:\kd ai\ai")


def load_config():
    with open(os.path.join(ROOT, "config", "models.json"), encoding="utf-8") as f:
        return json.load(f)


def ollama_url(cfg=None):
    cfg = cfg or load_config()
    host = os.environ.get("OLLAMA_HOST")
    if host:
        return host if host.startswith("http") else "http://" + host
    return cfg["ollama_url"]


def http_json(url, payload=None, timeout=600, method=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data, method=method or ("POST" if data is not None else "GET"),
        headers={"Content-Type": "application/json"})
    # Bypass any proxy env: local calls must stay local.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def installed_models(cfg=None):
    try:
        tags = http_json(ollama_url(cfg) + "/api/tags", timeout=5)
    except Exception:
        return {}
    return {m["name"]: m for m in tags.get("models", [])}


def has_model(name, installed):
    return name in installed or (":" not in name and name + ":latest" in installed)
