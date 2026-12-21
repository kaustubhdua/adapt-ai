"""Speed/memory benchmark for one Ollama model. Writes/merges eval/results/bench.json.

Measures (all from Ollama's own counters, on THIS machine, at the moment you run it):
  load_s       cold load time (model unloaded first)
  prefill_tps  prompt tokens/s (long prompt)
  decode_tps   generated tokens/s (short and long prompt), median of N repeats
  ram_mb       model memory reported by /api/ps
  free_ram_mb  free system RAM before the run (so you can judge how noisy it was)
Run with other heavy apps closed for clean numbers.
"""
import argparse, json, os, statistics, subprocess, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from common import ROOT, load_config, ollama_url, http_json  # noqa: E402

SHORT = "Write a Python function is_prime(n) with a docstring."
LONG_CODE = "\n".join(f"def func_{i}(a, b):\n    return (a + {i}) * b - {i}\n" for i in range(120))
LONG = "Review this code and list three possible issues:\n\n" + LONG_CODE


def free_ram_mb():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"], capture_output=True, text=True).stdout
    return int(out.strip()) // 1024


def chat(base, model, prompt, num_ctx, keep_alive="10m", max_tokens=96):
    # NOTE: Ollama reuses the KV cache of an identical prompt prefix, which makes repeated identical prompts
    # report absurd prefill speeds (seen: 27,000 tok/s). Callers must pass a different prompt every repeat.
    body = {"model": model, "stream": False, "keep_alive": keep_alive,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"num_ctx": num_ctx, "temperature": 0, "seed": 7, "num_predict": max_tokens}}
    return http_json(base + "/api/chat", body, timeout=3600)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--num-ctx", type=int, default=0)
    a = ap.parse_args()
    cfg = load_config()
    base = ollama_url(cfg)
    num_ctx = a.num_ctx or cfg["num_ctx"]["fast"]

    free = free_ram_mb()
    # cold load: unload, then time the first tiny request
    http_json(base + "/api/generate", {"model": a.model, "keep_alive": 0}, timeout=120)
    time.sleep(2)
    t = time.time()
    chat(base, a.model, "hi", num_ctx, max_tokens=1)
    load_s = round(time.time() - t, 1)
    try:
        ps = http_json(base + "/api/ps", timeout=10)
        ram = next((m["size"] // (1024 * 1024) for m in ps["models"] if m["name"] == a.model), None)
    except Exception:
        ram = None

    res = {"model": a.model, "num_ctx": num_ctx, "free_ram_mb_before": free, "load_s": load_s, "ram_mb": ram,
           "date": time.strftime("%Y-%m-%d %H:%M"), "threads": os.cpu_count()}
    for name, prompt in (("short", SHORT), ("long", LONG)):
        dec, pre = [], []
        for i in range(a.repeats):
            # unique first line per repeat (and per model run) defeats prompt-cache reuse -> honest prefill speed
            r = chat(base, a.model, f"[run {time.time_ns()}-{i}]\n" + prompt, num_ctx)
            dec.append(r["eval_count"] / (r["eval_duration"] / 1e9))
            pre.append(r["prompt_eval_count"] / max(r["prompt_eval_duration"], 1) * 1e9)
            print(f"[{a.model}] {name}: decode {dec[-1]:.2f} tok/s, prefill {pre[-1]:.1f} tok/s (prompt {r['prompt_eval_count']} tok)", flush=True)
        res[f"decode_tps_{name}"] = round(statistics.median(dec), 2)
        res[f"prefill_tps_{name}"] = round(statistics.median(pre), 1)
        res[f"prompt_tokens_{name}"] = r["prompt_eval_count"]
    print(json.dumps(res, indent=1))

    path = os.path.join(ROOT, "eval", "results", "bench.json")
    rows = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else []
    rows = [x for x in rows if x["model"] != a.model] + [res]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(rows, open(path, "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()
