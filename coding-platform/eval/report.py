"""Turn eval/results/*.json into Markdown tables.

  report.py            print to stdout
  report.py --out F    also write to F

Inputs (real field names):
  <model>__r<N>.json : {model, repair, started, ram_mb, summary{n,pass_first,pass_final,median_decode_tps,avg_task_s},
                        tasks{id: {kind, passed, first_try, attempts[{wall_s,gen_tokens,decode_tps,...,ok,note}]}}}
  bench.json         : [{model, num_ctx, free_ram_mb_before, load_s, ram_mb, date, threads,
                         decode_tps_short, prefill_tps_short, decode_tps_long, prefill_tps_long, prompt_tokens_*}]
Note: the eval result files do not record free RAM; that column comes from bench.json (a separate run).
"""
import argparse, glob, json, os, re, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
KINDS = ["write", "fix", "refactor", "explain"]


def load_runs():
    runs = []
    for f in sorted(glob.glob(os.path.join(RES, "*__r*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        d["_file"] = os.path.basename(f)
        runs.append(d)
    return runs


def load_bench():
    p = os.path.join(RES, "bench.json")
    return {b["model"]: b for b in json.load(open(p, encoding="utf-8"))} if os.path.exists(p) else {}


def per_kind(tasks, field):
    out = {}
    for k in KINDS:
        sel = [t for t in tasks.values() if t["kind"] == k]
        out[k] = f"{sum(bool(t[field]) for t in sel)}/{len(sel)}"
    return out


def fmt(v, nd=None):
    if v is None:
        return "n/a"
    return f"{v:.{nd}f}" if nd is not None else str(v)


def build():
    runs, bench = load_runs(), load_bench()
    L = []
    L += ["### Task results (private 18-task benchmark)", "",
          "| Model | Repair attempts | Pass first try | Pass final | write | fix | refactor | explain | "
          "Median decode tok/s | Avg s/task | Model RAM MB |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        s, t = r["summary"], r["tasks"]
        pk = per_kind(t, "passed")
        L.append(f"| {r['model']} | {r['repair']} | {s['pass_first']}/{s['n']} | {s['pass_final']}/{s['n']} | "
                 f"{pk['write']} | {pk['fix']} | {pk['refactor']} | {pk['explain']} | "
                 f"{fmt(s['median_decode_tps'])} | {fmt(s['avg_task_s'])} | {fmt(r.get('ram_mb'))} |")
    L += ["", "write/fix/refactor/explain columns count the FINAL pass (after repair attempts, if any). "
          "First-try per category:", "",
          "| Model | Repair | write | fix | refactor | explain |", "|---|---|---|---|---|---|"]
    for r in runs:
        pk = per_kind(r["tasks"], "first_try")
        L.append(f"| {r['model']} | {r['repair']} | {pk['write']} | {pk['fix']} | {pk['refactor']} | {pk['explain']} |")

    L += ["", "### Speed / memory (eval/bench.py, 3 repeats, median)", "",
          "| Model | Date | Free RAM before (MB) | Cold load (s) | Model RAM (MB, /api/ps) | Decode tok/s short prompt | "
          "Decode tok/s long prompt | Prefill tok/s long prompt (prompt tokens) | num_ctx |",
          "|---|---|---|---|---|---|---|---|---|"]
    for m, b in bench.items():
        L.append(f"| {m} | {b['date']} | {b['free_ram_mb_before']} | {b['load_s']} | {fmt(b['ram_mb'])} | "
                 f"{b['decode_tps_short']} | {b['decode_tps_long']} | {b['prefill_tps_long']} ({b['prompt_tokens_long']}) | {b['num_ctx']} |")

    L += ["", "### Failed tasks (final attempt)", "", "| Model | Repair | Task | Kind | Attempts | Last failure |", "|---|---|---|---|---|---|"]
    for r in runs:
        for tid, t in r["tasks"].items():
            if not t["passed"]:
                note = (t["attempts"][-1].get("note") or t["attempts"][-1].get("error") or "").strip().splitlines()
                last = next((x for x in reversed(note) if x.strip()), "")
                last = re.sub(r"\s+", " ", last)[:110].replace("|", "/")
                L.append(f"| {r['model']} | {r['repair']} | {tid} | {t['kind']} | {len(t['attempts'])} | `{last}` |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    md = build()
    print(md)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(md)
