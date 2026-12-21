"""Distil a big OPEN-weight coding model into training data for the local 7B (then fine-tune with kaggle_train.py).

  python train/distill.py --teacher groq:openai/gpt-oss-120b --prompts train/prompts/seed.txt [--samples 2] [--out train/data/distill]

How it works: for each prompt the teacher (via the local gateway) writes a solution AND plain-assert tests. We run the
tests against the solution in a throwaway directory; only passing pairs are kept as chat-format examples (same format as
mkdata.py). The teacher never sees your repos: prompts must be generic tasks (the seed file is written for this). Prompts
that overlap the private benchmark (eval/tasks.py) are dropped so the benchmark stays honest.

Safety/licence gate: the teacher must be listed in train/teachers.json with provider_terms_checked=true. That flag is YOURS
to set after reading the provider's terms on training with outputs; the weights licence alone is not enough.
Caveat: the tests are written by the same model, so "passes its own tests" filters out broken code, not wrong
understanding. Expect a modest, narrow gain. Judge it with the 18-task eval before and after.
"""
import argparse, hashlib, json, os, re, subprocess, sys, tempfile, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, os.path.join(HERE, "..", "eval"))
from common import AI_HOME  # noqa: E402

SYSTEM = "You are an expert Python programmer. Be precise and follow the requested output format exactly. Do not add explanations unless asked."
ASK = ("{task}\n\nReply with exactly two fenced code blocks and nothing else:\n"
       "1) ```python  the complete solution\n2) ```python  tests: plain `assert` statements only, 6 to 10 of them, covering edge cases; "
       "they run after the solution in the same file, so do not import the solution.")
DENY = re.compile(r"\b(os\.system|subprocess|shutil|os\.remove|os\.unlink|socket|urllib|requests|__import__|eval\(|exec\(|open\()")


def words(s):
    return set(re.findall(r"[a-z_]{3,}", s.lower()))


def eval_prompts():
    try:
        import tasks as T
        return [words(t["prompt"]) for t in T.T]
    except Exception:
        return []


def too_close(task, bench, thr=0.5):
    w = words(task)
    return any(w and b and len(w & b) / len(w | b) >= thr for b in bench)


def load_teacher(target):
    cfg = json.load(open(os.path.join(HERE, "teachers.json"), encoding="utf-8"))
    for t in cfg["teachers"]:
        if t["target"] == target:
            if not t.get("provider_terms_checked"):
                sys.exit(f"REFUSED: {target} is not cleared. Read the provider's terms on training with outputs, then set "
                         f"provider_terms_checked to true for it in train/teachers.json.")
            return t
    sys.exit(f"REFUSED: {target} is not listed in train/teachers.json (add it with its licence and source URL).")


def blocks(reply):
    return re.findall(r"```(?:python|py)?\s*\n(.*?)```", reply, re.S)


def run_tests(solution, tests, timeout=20):
    if DENY.search(solution) or DENY.search(tests):
        return False, "blocked by static denylist"
    with tempfile.TemporaryDirectory(dir=os.path.join(AI_HOME, "tmp")) as d:
        p = os.path.join(d, "t.py")
        open(p, "w", encoding="utf-8").write(solution + "\n\n" + tests + "\n")
        env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            r = subprocess.run([sys.executable, "-I", p], cwd=d, capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return False, "timeout"
        return r.returncode == 0, (r.stderr or r.stdout)[-200:]


def ask(target, task, port, key):
    body = {"model": target, "temperature": 0.7, "max_tokens": 1500, "stream": False,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": ASK.format(task=task)}]}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key, "X-AI-Max-Wait": "900"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=900) as r:
        return json.load(r)["choices"][0]["message"]["content"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--teacher", required=True)
    ap.add_argument("--prompts", required=True)
    ap.add_argument("--samples", type=int, default=2, help="attempts per prompt (different samples)")
    ap.add_argument("--out", default=os.path.join(HERE, "data", "distill"))
    ap.add_argument("--max-prompts", type=int, default=0)
    a = ap.parse_args()
    t = load_teacher(a.teacher)
    port = os.environ.get("AI_GATEWAY_PORT", "8787")
    kf = os.path.join(AI_HOME, "run", "gateway-key.txt")
    if not os.path.exists(kf):
        sys.exit("gateway has no key file: start it with scripts\\ai.ps1 gateway")
    key = open(kf).read().strip()
    os.makedirs(os.path.join(AI_HOME, "tmp"), exist_ok=True)
    bench = eval_prompts()
    tasks = [l.strip() for l in open(a.prompts, encoding="utf-8") if l.strip() and not l.startswith("#")]
    dropped = [x for x in tasks if too_close(x, bench)]
    tasks = [x for x in tasks if x not in dropped]
    if a.max_prompts:
        tasks = tasks[: a.max_prompts]
    print(f"{len(tasks)} prompts ({len(dropped)} dropped for overlap with the private benchmark); teacher {a.teacher} ({t['weights_licence']})")
    seen, kept, tried = set(), [], 0
    for i, task in enumerate(tasks, 1):
        for s in range(a.samples):
            tried += 1
            try:
                reply = ask(a.teacher, task, port, key)
            except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
                print(f"[{i}] request failed: {str(e)[:100]}"); continue
            b = blocks(reply)
            if len(b) < 2:
                continue
            sol, tests = b[0].strip("\n"), b[1].strip("\n")
            ok, note = run_tests(sol, tests)
            if not ok:
                print(f"[{i}.{s}] tests failed: {note.strip().splitlines()[-1][:80] if note.strip() else ''}"); continue
            h = hashlib.sha1((task + sol).encode()).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            kept.append({"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task + "\n\nReply with the complete solution in one ```python code block."},
                                      {"role": "assistant", "content": "```python\n" + sol + "\n```"}],
                         "meta": {"teacher": a.teacher, "licence": t["weights_licence"], "verified": "own-tests"}})
            print(f"[{i}.{s}] kept ({len(kept)} so far)", flush=True)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    cut = max(1, len(kept) // 20) if len(kept) >= 20 else 0
    with open(a.out + ".train.jsonl", "w", encoding="utf-8") as f:
        for ex in kept[cut:]:
            f.write(json.dumps(ex) + "\n")
    with open(a.out + ".valid.jsonl", "w", encoding="utf-8") as f:
        for ex in kept[:cut]:
            f.write(json.dumps(ex) + "\n")
    print(f"kept {len(kept)} of {tried} attempts -> {a.out}.train.jsonl ({len(kept) - cut}) / .valid.jsonl ({cut})")
    if len(kept) < 300:
        print("NOTE: under ~300 examples teaches style only; add more prompts (or --samples) before training.")


if __name__ == "__main__":
    main()
