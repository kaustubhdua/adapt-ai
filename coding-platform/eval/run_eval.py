"""Run the private benchmark against one local model.

  run_eval.py --model qwen2.5-coder:7b [--repair 2] [--only w01,f02] [--resume]

Writes eval/results/<model>__r<N>.json incrementally. Generated code is executed ONLY in a
scratch dir under E:\\ai\\tmp with a scrubbed environment, a 20 s timeout and a static
denylist (no subprocess/os.system/network/file deletion). It is a guard, not a sandbox.
"""
import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, HERE)
from common import AI_HOME, http_json, load_config, ollama_url  # noqa: E402
import tasks as T  # noqa: E402

PY = os.path.join(AI_HOME, "venv", "Scripts", "python.exe")
DENY = re.compile(r"\b(os\.system|subprocess|shutil\.rmtree|os\.remove|os\.unlink|socket|urllib|requests|"
                  r"__import__|eval\(|exec\()")
SYSTEM = ("You are an expert Python programmer. Be precise and follow the requested output format exactly. "
          "Do not add explanations unless asked.")


def build_prompt(t):
    parts = [t["prompt"], ""]
    for name, body in (t.get("starter") or {}).items():
        parts += [f"### {name}", "```python", body.rstrip(), "```", ""]
    if t.get("visible_test"):
        parts += ["### Failing test", "```python", t["visible_test"], "```", ""]
    if t["kind"] == "explain":
        parts.append("Answer in plain text.")
    else:
        parts.append(f"Reply with the COMPLETE new contents of {t['target']} in ONE ```python code block.")
    return "\n".join(parts)


def extract_code(reply):
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", reply, re.S)
    if not blocks:
        return None
    return max(blocks, key=len).strip("\n") + "\n"


def chat(cfg, model, messages, num_ctx, num_predict):
    t0 = time.time()
    r = http_json(ollama_url(cfg) + "/api/chat", {
        "model": model, "messages": messages, "stream": False, "keep_alive": "30m",
        "options": {"temperature": 0, "seed": 7, "num_ctx": num_ctx, "num_predict": num_predict}},
        timeout=3600)
    wall = time.time() - t0
    ev, evd = r.get("eval_count", 0), r.get("eval_duration", 1)
    pe, ped = r.get("prompt_eval_count", 0), r.get("prompt_eval_duration", 1)
    return r["message"]["content"], {
        "wall_s": round(wall, 2), "gen_tokens": ev, "prompt_tokens": pe,
        "decode_tps": round(ev / (evd / 1e9), 2) if ev else 0.0,
        "prefill_tps": round(pe / (ped / 1e9), 2) if pe and ped > 1 else 0.0,
        "load_s": round(r.get("load_duration", 0) / 1e9, 2)}


def run_check(t, code, work):
    if DENY.search(code):
        return False, "blocked by static denylist"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    for name, body in (t.get("starter") or {}).items():
        with open(os.path.join(work, name), "w", encoding="utf-8") as f:
            f.write(body)
    with open(os.path.join(work, t["target"]), "w", encoding="utf-8") as f:
        f.write(code)
    with open(os.path.join(work, "check_hidden.py"), "w", encoding="utf-8") as f:
        f.write(t["test"])
    env = {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"), "PYTHONDONTWRITEBYTECODE": "1",
           "TEMP": os.path.join(AI_HOME, "tmp"), "TMP": os.path.join(AI_HOME, "tmp")}
    try:
        p = subprocess.run([PY, "check_hidden.py"], cwd=work, env=env, capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return False, "timeout (20s) - infinite loop or too slow"
    out = (p.stdout + p.stderr).strip()
    return p.returncode == 0 and "OK" in p.stdout, out[-900:]


def check_explain(t, reply):
    miss = [rx for rx in t["answer_all"] if not re.search(rx, reply, re.I)]
    return (not miss), ("missing: " + "; ".join(miss)) if miss else "all patterns matched"


def free_ram_mb():
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                             capture_output=True, text=True, timeout=30).stdout
        return int(out.strip()) // 1024
    except Exception:
        return None


def ram_mb(cfg, model):
    try:
        for m in http_json(ollama_url(cfg) + "/api/ps", timeout=5).get("models", []):
            if m["name"].startswith(model.split(":")[0]):
                return round(m.get("size", 0) / 1048576)
    except Exception:
        pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--repair", type=int, default=0, help="extra attempts after a failed check")
    ap.add_argument("--only", default="")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--num-ctx", type=int, default=4096)
    a = ap.parse_args()
    cfg = load_config()
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    out_path = os.path.join(HERE, "results", a.model.replace(":", "_").replace("/", "_") + f"__r{a.repair}.json")
    res = {"model": a.model, "repair": a.repair, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "tasks": {}}
    if a.resume and os.path.exists(out_path):
        res = json.load(open(out_path, encoding="utf-8"))
        # tasks that only errored (server error, e.g. HTTP 404) are re-run on resume; mark them
        for tid in [k for k, v in res["tasks"].items() if any("error" in x for x in v["attempts"])]:
            res.setdefault("rerun_after_error", {})[tid] = res["tasks"].pop(tid)["attempts"][0].get("error")
    res.setdefault("free_ram_mb_log", []).append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "free_ram_mb": free_ram_mb(),
                                                  "only": a.only or "all", "resume": a.resume})
    only = [s for s in a.only.split(",") if s]
    for t in T.T:
        if only and not any(t["id"].startswith(o) for o in only):
            continue
        if t["id"] in res["tasks"]:
            continue
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": build_prompt(t)}]
        attempts, passed = [], False
        for n in range(a.repair + 1):
            try:
                reply, st = chat(cfg, a.model, msgs, a.num_ctx, 300 if t["kind"] == "explain" else 1200)
            except Exception as e:  # server error / timeout
                attempts.append({"error": str(e)[:200]})
                break
            if t["kind"] == "explain":
                ok, note = check_explain(t, reply)
            else:
                code = extract_code(reply)
                ok, note = (False, "no code block in reply") if code is None else run_check(
                    t, code, os.path.join(AI_HOME, "tmp", "eval", t["id"]))
            attempts.append(dict(st, ok=ok, note=note[-300:]))
            print(f"[{a.model}] {t['id']} try{n + 1}: {'PASS' if ok else 'FAIL'}  "
                  f"{st['decode_tps']} tok/s  {st['wall_s']}s  {note[-80:].strip()!r}", flush=True)
            if ok:
                passed = True
                break
            if t["kind"] == "explain":
                break  # temperature 0 + same prompt = identical reply; retrying only wastes time
            if t["kind"] != "explain" and n < a.repair:
                msgs += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": "The check failed with this output:\n```\n" + note[-700:] +
                          f"\n```\nReturn the COMPLETE corrected {t['target']} in ONE ```python code block."}]
        res["tasks"][t["id"]] = {"kind": t["kind"], "passed": passed, "first_try": bool(attempts and attempts[0].get("ok")),
                                 "attempts": attempts, "free_ram_mb": free_ram_mb()}
        res["ram_mb"] = ram_mb(cfg, a.model) or res.get("ram_mb")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
    tt = res["tasks"]
    tps = [x["decode_tps"] for v in tt.values() for x in v["attempts"] if x.get("decode_tps")]
    res["summary"] = {"n": len(tt), "pass_first": sum(v["first_try"] for v in tt.values()),
                      "pass_final": sum(v["passed"] for v in tt.values()),
                      "median_decode_tps": round(statistics.median(tps), 2) if tps else None,
                      "avg_task_s": round(sum(x.get("wall_s", 0) for v in tt.values() for x in v["attempts"]) / max(len(tt), 1), 1)}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    print("SUMMARY", json.dumps(res["summary"]))


if __name__ == "__main__":
    main()
