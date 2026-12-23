"""Does the panel beat one model? Same questions, same local models, graded by exact answer.

  python eval/panel_bench.py [--budget 600] [--out ai/logs/panel-bench.jsonl]

Each question has one correct short answer (what a Python snippet prints). 'single' is the strongest local model
alone with the same answer prompt; 'panel' is tools/panel.py with the members the engine would pick. Results are
appended to the JSONL file, one line per (question, system), and a summary is printed at the end.
"""
import argparse, json, os, re, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import panel  # noqa: E402
import server  # noqa: E402
from common import AI_HOME, load_config  # noqa: E402

Q = [
    ("print(3 // -2)", "-2"),
    ("print(round(2.5))", "2"),
    ("a = [1, 2, 3]\nb = a\nb += [4]\nprint(len(a))", "4"),
    ("def f(x=[]):\n    x.append(1)\n    return len(x)\nf()\nprint(f())", "2"),
    ('print(bool("False"))', "True"),
    ('print("abc"[::-1][1])', "b"),
    ("print(0.1 + 0.2 == 0.3)", "False"),
    ("s = {1, 2}\ns.add(2)\nprint(len(s))", "2"),
    ("x = (1,)\nprint(type(x).__name__)", "tuple"),
    ('print(int("0x10", 16))', "16"),
    ("print(list(range(5))[-2:])", "[3, 4]"),
    ("d = {}\nd.setdefault('k', []).append(1)\nd.setdefault('k', []).append(2)\nprint(d['k'])", "[1, 2]"),
]


def norm(s):
    s = (s or "").strip().strip("`").strip()
    s = re.sub(r"^(it )?(prints|outputs|output is|the output is|result is)\s*:?\s*", "", s, flags=re.I)
    return s.strip().strip("`'\" .")


def correct(short, want):
    got = norm(short)
    return got == want or got.replace(" ", "") == want.replace(" ", "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=600)
    ap.add_argument("--out", default=os.path.join(AI_HOME, "logs", "panel-bench.jsonl"))
    ap.add_argument("--only", choices=["single", "panel"], default=None)
    a = ap.parse_args()
    cfg = load_config()
    members = server.panel_members(cfg)
    call = server.panel_call(cfg)
    lead = members[0]
    print("members:", ", ".join(f"{m['model']} ({m['family']})" for m in members), flush=True)
    score = {"single": [0, 0, 0.0], "panel": [0, 0, 0.0]}
    for i, (code, want) in enumerate(Q, 1):
        question = f"What exactly does this Python 3 code print?\n\n```python\n{code}\n```"
        for system in ("single", "panel"):
            if a.only and system != a.only:
                continue
            t = time.time()
            try:
                if system == "single":
                    text = call(dict(lead), [{"role": "system", "content": panel.SOLVE}, {"role": "user", "content": question}])
                    short, extra = panel.short_answer(text), {}
                else:
                    r = panel.run(question, [dict(m) for m in members], call, budget_s=a.budget)
                    short, extra = r.get("short", ""), {k: r.get(k) for k in ("confidence", "agreement", "rounds", "calls")}
                    extra["members"] = [x["short"] for x in r.get("answers", [])]
            except Exception as e:
                short, extra = "", {"error": str(e)[:200]}
            ok = correct(short, want)
            sec = round(time.time() - t, 1)
            s = score[system]
            s[0] += ok; s[1] += 1; s[2] += sec
            row = {"q": i, "system": system, "want": want, "got": short, "ok": ok, "seconds": sec, **extra}
            print(json.dumps(row), flush=True)
            os.makedirs(os.path.dirname(a.out), exist_ok=True)
            with open(a.out, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
    for k, (ok, n, sec) in score.items():
        if n:
            print(f"{k:7} {ok}/{n} correct, {sec / n:.0f} s per question", flush=True)


if __name__ == "__main__":
    main()
