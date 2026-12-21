"""Run the private 18-task benchmark on a hosted model through the local gateway.

  python eval/run_eval_gateway.py --target groq:openai/gpt-oss-120b [--repair 2] [--only fix]

--target is "<provider name from config/providers.json>:<model id>" (find ids with: scripts\\ai.ps1 probe).
Uses the same prompts, temperature 0 and automatic checks as run_eval.py, so pass rates are comparable with the local
models. Speed here is wall-clock per task including network and any rate-limit wait, NOT decode speed, so do not compare
it with the local tokens/second column. Prompts and your task code go to that provider: these are the benchmark tasks
only, never your own code. Results: eval/results/gw_<provider>_<model>__r<N>.json (shown by eval/report.py).
"""
import argparse, json, os, re, statistics, sys, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import run_eval as R  # noqa: E402  (reuses SYSTEM, build_prompt, extract_code, run_check, check_explain)
import tasks as T  # noqa: E402
from common import AI_HOME  # noqa: E402


def gateway_call(target, messages, max_tokens, port, key):
    body = {"model": target, "messages": messages, "temperature": 0, "seed": 7, "max_tokens": max_tokens, "stream": False}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                                          "X-AI-Max-Wait": "900"})
    t0 = time.time()
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=1800) as r:
        j = json.load(r)
        served = r.headers.get("X-AI-Provider", "?") + "/" + r.headers.get("X-AI-Model", "?")
    u = j.get("usage") or {}
    return j["choices"][0]["message"]["content"], {
        "wall_s": round(time.time() - t0, 2), "gen_tokens": u.get("completion_tokens", 0),
        "prompt_tokens": u.get("prompt_tokens", 0), "decode_tps": 0.0, "prefill_tps": 0.0, "load_s": 0.0, "served_by": served}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="provider:model, e.g. groq:openai/gpt-oss-120b")
    ap.add_argument("--repair", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    if ":" not in a.target:
        sys.exit("--target must look like provider:model (see scripts\\ai.ps1 probe)")
    port = os.environ.get("AI_GATEWAY_PORT", "8787")
    keyf = os.path.join(AI_HOME, "run", "gateway-key.txt")
    if not os.path.exists(keyf):
        sys.exit("gateway has no key file: start it first with scripts\\ai.ps1 gateway")
    key = open(keyf).read().strip()
    name = "gw_" + re.sub(r"[^A-Za-z0-9._-]+", "_", a.target)
    out_path = os.path.join(HERE, "results", f"{name}__r{a.repair}.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    res = {"model": a.target, "repair": a.repair, "hosted": True, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "tasks": {}}
    if a.resume and os.path.exists(out_path):
        res = json.load(open(out_path, encoding="utf-8"))
    only = [s for s in a.only.split(",") if s]
    for t in T.T:
        if (only and not any(t["id"].startswith(o) for o in only)) or t["id"] in res["tasks"]:
            continue
        msgs = [{"role": "system", "content": R.SYSTEM}, {"role": "user", "content": R.build_prompt(t)}]
        attempts, passed = [], False
        for n in range(a.repair + 1):
            try:
                reply, st = gateway_call(a.target, msgs, 300 if t["kind"] == "explain" else 1200, port, key)
            except urllib.error.HTTPError as e:
                attempts.append({"error": f"HTTP {e.code}: {e.read()[:150]!r}"}); break
            except Exception as e:
                attempts.append({"error": str(e)[:200]}); break
            if t["kind"] == "explain":
                ok, note = R.check_explain(t, reply)
            else:
                code = R.extract_code(reply)
                ok, note = (False, "no code block in reply") if code is None else R.run_check(
                    t, code, os.path.join(AI_HOME, "tmp", "eval", t["id"]))
            attempts.append(dict(st, ok=ok, note=note[-300:]))
            print(f"[{a.target}] {t['id']} try{n + 1}: {'PASS' if ok else 'FAIL'}  {st['wall_s']}s  via {st['served_by']}", flush=True)
            if ok:
                passed = True; break
            if t["kind"] != "explain" and n < a.repair:
                msgs += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": "The check failed with this output:\n```\n" + note[-700:] +
                          f"\n```\nReturn the COMPLETE corrected {t['target']} in ONE ```python code block."}]
        res["tasks"][t["id"]] = {"kind": t["kind"], "passed": passed, "first_try": bool(attempts and attempts[0].get("ok")), "attempts": attempts}
        json.dump(res, open(out_path, "w", encoding="utf-8"), indent=1)
    tt = res["tasks"]
    res["summary"] = {"n": len(tt), "pass_first": sum(v["first_try"] for v in tt.values()), "pass_final": sum(v["passed"] for v in tt.values()),
                      "median_decode_tps": None,
                      "avg_task_s": round(sum(x.get("wall_s", 0) for v in tt.values() for x in v["attempts"]) / max(len(tt), 1), 1)}
    json.dump(res, open(out_path, "w", encoding="utf-8"), indent=1)
    print("SUMMARY", json.dumps(res["summary"]))


if __name__ == "__main__":
    main()
