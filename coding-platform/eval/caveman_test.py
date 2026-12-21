"""Measure 'caveman-style' system prompt vs a plain one on the local model (Ollama /api/chat).

5 coding-question prompts in the style of eval/tasks.py explain/refactor tasks (the word limits that
tasks.py puts in its prompts are removed, otherwise the baseline is already short).
temperature 0, seed 7. Records eval_count (generated tokens) and prompt_eval_count (input tokens,
includes the system prompt). Answers are saved so they can be read by eye.

  caveman_test.py --model qwen2.5-coder:7b
"""
import argparse, json, os, subprocess, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from common import ROOT, load_config, ollama_url, http_json  # noqa: E402

PLAIN = "You are a helpful coding assistant."

# Transcribed from the 'Say less: the caveman voice' rule table in the JuliusBrussee/caveman README
# (main branch, read 2026-12-15). The shipped rules file (~1,160 input tokens per the README) was NOT
# fetched, so the real rules cost more input tokens than this version.
CAVEMAN = """You are a helpful coding assistant. Reply in caveman voice: say less.
- Answer first: [thing] [action] [reason]. [next step]. No greeting, no "let me", no recap.
- One idea per sentence. Controlled English (ASD-STE100): 20 words max per sentence, active voice, one term per thing.
- Meaning never dropped: articles can go. Never drop "not", "never", "no", "only". Numbers and units stay exact.
- Payload verbatim: code, commands, paths and error messages untouched, character for character.
- No theater: no filler, no chatter. If caveman phrasing is not shorter, plain wins.
- Security warnings, irreversible actions and confused users get full sentences."""

HAS_DUP = """def has_duplicate(items):
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[i] == items[j]:
                return True
    return False"""
DEFARG = """def f(x, acc=[]):
    acc.append(x)
    return acc

print(f(1))   # [1]
print(f(2))   # [1, 2]  <- why?"""
REGEX = r'''import re
PATTERN = re.compile(r"^(?:\d{3}-){2}\d{4}$")'''
TYPEH = """def count_long(words, limit):
    c = 0
    for w in words:
        if len(w) > limit:
            c += 1
    return c"""
CART = """def new_cart():
    return {"items": {}}

def add(cart, name, price, qty=1):
    cart["items"][name] = (price, qty)

def total(cart):
    return sum(p * q for p, q in cart["items"].values())"""

PROMPTS = [
    ("e01_complexity", f"What is the time complexity of has_duplicate below, and how would you make it faster?\n\n```python\n{HAS_DUP}\n```"),
    ("e02_default_arg", f"Why does the second call below print [1, 2] instead of [2]?\n\n```python\n{DEFARG}\n```"),
    ("e03_regex", f"In plain English, what strings does PATTERN match? Give one example.\n\n```python\n{REGEX}\n```"),
    ("r03_style", f"How would you refactor count_long below to be more idiomatic Python, and why?\n\n```python\n{TYPEH}\n```"),
    ("r02_style", f"This cart is built from loose functions on a dict. What are the pros and cons of turning it into a class?\n\n```python\n{CART}\n```"),
]


def free_ram_mb():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"], capture_output=True, text=True).stdout
    return int(out.strip()) // 1024


def ask(base, model, system, user, cap):
    r = http_json(base + "/api/chat", {
        "model": model, "stream": False, "keep_alive": "30m",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "options": {"temperature": 0, "seed": 7, "num_ctx": 4096, "num_predict": cap}}, timeout=3600)
    return {"text": r["message"]["content"], "eval_count": r["eval_count"], "prompt_eval_count": r["prompt_eval_count"],
            "truncated": r.get("done_reason") == "length"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen2.5-coder:7b")
    ap.add_argument("--cap", type=int, default=400, help="num_predict cap per answer")
    a = ap.parse_args()
    base = ollama_url(load_config())
    out = {"model": a.model, "date": time.strftime("%Y-%m-%d %H:%M"), "free_ram_mb_before": free_ram_mb(),
           "cap": a.cap, "rows": []}
    for pid, q in PROMPTS:
        row = {"id": pid}
        for name, system in (("plain", PLAIN), ("caveman", CAVEMAN)):
            row[name] = ask(base, a.model, system, q, a.cap)
            print(pid, name, row[name]["eval_count"], row[name]["prompt_eval_count"], flush=True)
        out["rows"].append(row)
    path = os.path.join(ROOT, "eval", "results", "caveman_test.json")
    json.dump(out, open(path, "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()
