"""Automatic task routing: pick the task type, the skill(s) and the best agent from the prompt alone. You never choose by hand.

  python tools/auto.py plan "fix the failing pytest in utils" [--repo R]            -> JSON plan (no model, no network)
  python tools/auto.py do   "prompt" --repo R [--test CMD] [--max-agents 3] [--model auto] [--timeout 900]
                                                                                    -> run with failover, never merges

plan: task_type (rules: keywords + file hints), up to 2 skills (curated per type + BM25 suggestions that pass a score floor and
      a generic-plugin/relevance filter; none when nothing matches well), ranked agents with a one-line reason each.
do  : final prompt = trimmed skill text + ctx context (if available) + your prompt; the top agent runs in a throwaway git worktree
      between a BEFORE and an AFTER checkpoint; your test command is re-run on the final tree; a crash, timeout, rate-limit message,
      empty diff or failing tests reset the worktree to the BEFORE checkpoint and fall over to the next agent.
Honest limit: this is a guard rail, not an OS sandbox (same as tools/agent.py). Ranking is rule-based; quality is not measured here.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import AI_HOME, ROOT  # noqa: E402

TASK_TYPES = ["bugfix", "feature", "refactor", "review", "tests", "explain", "frontend", "backend", "devops", "data",
              "docs", "security", "git/pr", "other"]

# ------------------------------------------------------------------ classification rules
# (task_type, weight, regex). Regexes run on the lower-cased prompt. Scores add up; the highest wins.
RULES = [
    # git / PR first: very specific phrases
    ("git/pr", 5, r"\b(pull request|pr description|pr title|merge conflicts?|rebase|cherry-?pick|squash|commit message|git (log|blame|bisect|history|stash|branch|tag)|changelog entry|release notes)\b"),
    ("git/pr", 3, r"\b(open (a )?pr|create (a )?pr|write (a )?pr|resolve (the )?conflicts?)\b"),
    # tests
    ("tests", 6, r"\b(write|add|create|generate|extend|improve|increase)\b.{0,25}\b(unit |integration |regression |e2e |end-to-end )?(tests?|test cases?|test suite|specs?|coverage)\b"),
    ("tests", 6, r"\b(regression|unit|integration|e2e|edge[- ]case|smoke) tests?\b|\btests? for\b|\bcover(s|ing)? .{0,40}\b(with|using) (pytest|unittest|jest|tests?)\b"),
    ("tests", 5, r"\b(unit tests?|test coverage|test cases?|mock(s|ing)?|fixtures?|property-based|snapshot tests?)\b"),
    ("tests", 3, r"\b(pytest|unittest|jest|vitest|mocha|tdd)\b"),
    # bugfix
    ("bugfix", 6, r"\b(fix|repair|resolve|debug|diagnose|patch)\b.{0,40}\b(bug|error|crash|exception|traceback|fail(s|ing|ed|ure)?|broken|issue|regression|leak|hang|freeze|wrong|incorrect)\b"),
    ("bugfix", 5, r"\b(bug|bugs|traceback|stack ?trace|exception|segfault|crash(es|ing|ed)?|regression|off-by-one|null pointer|nullpointer|keyerror|typeerror|attributeerror|valueerror|indexerror|undefined is not|cannot read propert)\b"),
    ("bugfix", 5, r"\b(fail(s|ing|ed)?|broken|doesn'?t work|does not work|not working|returns? (the )?wrong|incorrect(ly)?|should (return|be|raise)|instead of|hangs?|deadlock|race condition|flaky)\b"),
    ("bugfix", 5, r"\b(off[- ]by[- ]one|off by one|freez(e|es|ing)|froze|throws? (an? )?\w*(error|exception)|raises? (an? )?\w*(error|exception)|gets? stuck|never (finishes|returns|ends)|infinite loop|memory leak|is wrong|are wrong|what is wrong)\b"),
    ("bugfix", 6, r"\b(tests?|builds?|ci|pipeline|checks?) (are |is |keeps? |started )?(fail(s|ing|ed)?|broken|red)\b|\bmake (them|it|the tests?) pass\b|\bturn .{0,20} green\b"),
    ("bugfix", 2, r"\b(fix|debug|troubleshoot)\b"),
    # feature
    ("feature", 5, r"\b(add|implement|create|build|introduce|support|write|make|develop)\b.{0,50}\b(feature|function|method|class|command|option|flag|helper|parser|support|ability|capability|parameter|argument|option|setting)\b"),
    ("feature", 5, r"\b(let|allow|enable) (the )?(users?|people|admins?|customers?)\b|\busers? (can|should be able to)\b|\bexport .{0,30}\bas (json|csv|xml|yaml|pdf)\b"),
    ("feature", 5, r"\b(write|create|make|build) (a |an )?(small |simple |quick |tiny )?(script|tool|utility|program|bot|app|library)\b"),
    ("feature", 3, r"\b(implement|new feature|add support|add a|add an|build a|create a)\b"),
    # building something whose behaviour is already specified: "implement the library described in ...", "fill in a.py, b.py"
    ("feature", 6, r"\b(implement|build|create|write|develop)\b.{0,60}\b(library|module|package|service|system|api|application|app|project|cli)\b"),
    ("feature", 6, r"\bfill in\b.{0,80}\.(py|js|ts|go|rs|java|rb|cs)\b"),
    # refactor
    ("refactor", 7, r"\b(refactor(ing)?|restructure|reorgani[sz]e|clean ?up|simplify|deduplicate|dedupe|extract (a |the )?(function|method|class|module)|extract .{0,40}\binto (its own|a (new|separate|dedicated)|their own) (module|function|class|file|method)|tidy( up)?|convert .{0,30} (to|into) (async|await|classes|dataclasses?|typescript|a class|functions?)|rename|split (up )?(the |this )?(file|module|class|function)|move .{0,20} (to|into) (a )?(new )?(module|file)|decouple|modernize|migrate (to|from))\b"),
    ("refactor", 3, r"\b(readab(le|ility)|tech(nical)? debt|code smell|too long|god (class|object)|duplicate(d)? code|dead code|type hints?|annotate|a mess|messy|spaghetti|unmaintainable|hard to read)\b"),
    # review
    ("review", 7, r"\b(code review|review (the |my |this |these |our )?(code|diff|changes?|pr|pull request|patch|commit|module|file|implementation)|audit (the |my |this )?(code|codebase)|critique|look over|sanity.?check|give feedback on|take a look at (my|the|this)|tell me what('s| is) wrong with|is this (implementation|approach|design) (good|ok|reasonable|sound))\b"),
    ("review", 3, r"\b(review|reviewer)\b"),
    # explain
    ("explain", 7, r"\b(explain|walk me through|walkthrough|what does .{0,60} do|how does .{0,60} work|how is .{0,40} (implemented|structured)|why does|why is|summari[sz]e|describe|understand|what is the purpose|where is .{0,40} (defined|used|handled)|tell me about|overview of)\b"),
    ("explain", 4, r"\b(how (does|do|did|is|are)|what (is|are|does))\b"),
    # frontend
    ("frontend", 6, r"\b(frontend|front-end|ui|ux|css|html|scss|sass|tailwind|react|vue|svelte|angular|jsx|tsx|next\.?js|navbar|sidebar|button|modal|dropdown|layout|responsive|dark mode|theme|animation|component|styling|stylesheet|landing page|webpage|web page|dashboard page|form validation|accessib(le|ility)|a11y|font|icon|animat\w*|gestures?|layout shift|swipe|polish|redesign|transitions?|easing|padding|margin|spacing|focus ring|hover|flexbox|grid layout|mobile|small screens?|widescreen|inputs?|tooltip|carousel|style the|pixel|viewport|breakpoint|screen size)\b"),
    # backend
    ("backend", 6, r"\b(backend|back-end|rest(ful)?|graphql|api|endpoint|route|middleware|controller|orm|database|db|sql|schema|migration|query|queries|postgres(ql)?|mysql|sqlite|redis|cache|queue|worker|server|jwt|oauth|auth(entication|orization)?|login|session|webhook|fastapi|flask|django|express|grpc|pagination|rate.?limit)\b"),
    # devops
    ("devops", 7, r"\b(docker(file|ize)?|dockerize|kubernetes|k8s|helm|terraform|ansible|ci/cd|ci pipeline|github actions?|gitlab ci|workflow file|\.github|deploy(ment|ing)?|nginx|systemd|build pipeline|makefile|release pipeline|infrastructure|monitoring|logging setup|env(ironment)? variables?|bash script|powershell script|cron|ci|ci job|lints? on every push|on every push|containeri[sz]e|compose|deploy script|systemd|nginx)\b"),
    # data
    ("data", 6, r"\b(pandas|numpy|dataframe|csv|parquet|etl|notebook|jupyter|spark|dataset|data pipeline|aggregat(e|ion)|plot|chart|matplotlib|statistics|machine learning|ml model|train(ing)? (a )?model|feature engineering|sklearn|scikit)\b"),
    # docs
    ("docs", 7, r"\b(readme|documentation|docs?|docstrings?|(add|write|improve|update) (some |inline |code )?comments|changelog|tutorial|usage guide|api docs|jsdoc|sphinx|mkdocs|adr|write up|writeup|man page|contributing guide)\b"),
    # security
    ("security", 8, r"\b(security|vulnerab(le|ility|ilities)|cve|xss|csrf|sql injection|injection|sanitiz(e|ation)|hardening|exploit|secrets? (leak|in)|hard-?coded (\w+ )?(password|secret|key|token|credentials?)|rotate (the )?(secrets?|keys?|tokens?)|api keys? (in|leak)|penetration|threat model|owasp|encrypt(ion)?|password hash(ing)?|insecure|ssrf|path traversal)\b"),
]

# file-extension / filename hints: (regex on file names mentioned in the prompt or present in the repo), task_type, weight
FILE_HINTS = [
    (r"\.(tsx|jsx|css|scss|sass|less|html|vue|svelte)\b", "frontend", 3),
    (r"\.(sql|prisma)\b|\bmigrations?/|\bschema\.", "backend", 3),
    (r"\b(dockerfile|docker-compose|makefile|jenkinsfile|\.github/workflows|\.gitlab-ci|\.tf|\.ya?ml|\.sh|\.ps1)\b|\.github", "devops", 3),
    (r"\.(csv|parquet|ipynb)\b", "data", 3),
    (r"\.(md|rst|txt)\b|readme|changelog", "docs", 3),
    (r"\btest_\w+\.py|\w+\.(test|spec)\.[jt]sx?|\b\w+_test\.(go|py)", "tests", 3),
]

# Curated best skills per task type (ids from tools/skills.py). Only ids that exist in the catalogue are used.
CURATED = {
    "bugfix":   ["superpowers:systematic-debugging", "mattpocock-skills:diagnosing-bugs", "engineering:debug"],
    "feature":  ["superpowers:test-driven-development", "mattpocock-skills:tdd"],
    "refactor": ["engineering:tech-debt", "zizi-skills:code-quality", "mattpocock-skills:codebase-design"],
    "review":   ["code-review:code-review", "engineering:code-review", "superpowers:requesting-code-review"],
    "tests":    ["superpowers:test-driven-development", "engineering:testing-strategy", "mattpocock-skills:tdd"],
    "explain":  [],
    "frontend": ["taste-skill:design-taste-frontend", "frontend-design:frontend-design", "zizi-skills:frontend"],
    "backend":  ["backend-design:think-before-coding", "backend-design:query-discipline"],
    "devops":   ["engineering:deploy-checklist", "zizi-skills:infrastructure"],
    "data":     [],
    "docs":     ["engineering:documentation"],
    "security": ["backend-design:security-discipline", "zizi-skills:security-and-hardening"],
    "git/pr":   ["mattpocock-skills:resolving-merge-conflicts", "zizi-skills:git-sync"],
    "other":    [],
}
# UI sub-routing: first matching rule wins and replaces the generic curated skill (only ids that exist are used).
# (types it may apply to, regex on the lower-cased prompt, skill ids in preference order)
UI_REFINE = [
    ({"frontend", "review", "refactor"}, r"\b(audit|review|critique|check)\b.{0,40}\b(ui|ux|design|interface|page|screen|layout|accessibility|a11y)\b|\b(ui|ux|design|accessibility|a11y) (audit|review|critique)\b",
     ["impeccable:audit"]),
    ({"frontend", "feature"}, r"\b(layout shift|cls|gestures?|drag|swipe|bottom sheet|interrupt(ible)?|easing|spring|choreograph|animat\w*|transitions?|motion|micro-?interactions?)\b",
     ["emil:animate", "emil:improve-animations", "emil:emil-design-eng"]),
    ({"frontend", "feature", "refactor"}, r"\b(redesign|re-design|polish|make (it|this) (look|feel) (better|good|professional|modern)|landing page|marketing page|design system|visual (identity|polish)|anti-?slop)\b",
     ["impeccable:impeccable", "taste-skill:design-taste-frontend"]),
]
# curated skills only apply when the classification is confident enough; explain/other get none by design
MIN_CURATED_SCORE = 5
# BM25 suggestions: eligible skills are those from generic engineering plugins (vendor plugins only if the prompt names the vendor)
GENERIC_PLUGINS = {"superpowers", "engineering", "mattpocock-skills", "coding-skills", "backend-design", "zizi-skills",
                   "feature-dev", "code-review", "frontend-design", "senior-engineering-partner", "codex-review",
                   "ui-consistency"}
VENDOR_WORDS = {"databricks": ["databricks"], "datahub-skills": ["datahub"], "datahub-cloud": ["datahub"],
                "twilio-developer-kit": ["twilio"], "vercel": ["vercel"], "expo": ["expo", "react native"],
                "neon": ["neon"], "shopify-app-builder": ["shopify"], "slack": ["slack"], "fastly-agent-toolkit": ["fastly"],
                "mlflow": ["mlflow"], "dominodatalab": ["domino"], "aws-data-analytics": ["aws", "glue", "redshift", "flink"],
                "probabl-skills": ["scikit", "sklearn", "skore"], "figma": ["figma"], "wix": ["wix"]}
SUGGEST_MIN_SCORE = 12.0         # BM25 floor, hand-set from ~7 spot checks (good picks 12-22, bad picks 7-12): a heuristic, not a measured optimum
SUGGEST_MIN_WORDS = 3            # prompts shorter than this never get a BM25 skill
SUGGEST_CATS = {                 # skill categories that make sense for a task type
    "bugfix": {"debugging", "testing", "coding", "review", "backend"}, "feature": {"coding", "testing", "planning", "backend", "design"},
    "refactor": {"review", "coding", "planning"}, "review": {"review", "testing", "coding"},
    "tests": {"testing", "coding", "debugging"}, "explain": {"docs", "coding"}, "frontend": {"design", "coding"},
    "backend": {"backend", "coding", "devops"}, "devops": {"devops", "coding"}, "data": {"data"}, "docs": {"docs"},
    "security": {"review", "backend", "coding", "devops"}, "git/pr": {"devops", "review", "coding"}, "other": set(),
}

# ------------------------------------------------------------------ agents
# preference weights per task_type (added to a status score). ids not installed/wired are dropped.
AGENT_PREF = {
    "small": {"aider": 4, "pi": 2, "mini-swe-agent": 2},                      # single-file / small edits: whole-file editors suit small models
    "multi": {"openhands": 4, "opencode": 4, "qwen": 4, "kilo": 3, "codex": 3, "continue-cli": 2},   # multi-file work
}
TYPE_SIZE = {"bugfix": "small", "tests": "small", "docs": "small", "refactor": "multi", "feature": "multi", "frontend": "multi",
             "backend": "multi", "devops": "small", "data": "small", "security": "multi", "review": "small", "explain": "small",
             "git/pr": "small", "other": "small"}
MULTI_FILE_RX = re.compile(r"(\b[\w/-]+\.(py|js|ts|go|rs|java|rb|cs)\b.{1,120}){3,}|\b(across|all (the )?(files|modules|callers|usages)|every (file|module|call)|whole (repo|project|codebase)|"
                           r"entire (repo|project|codebase)|multiple files|several files|project-wide|codebase-wide|rename .{0,30} everywhere)\b", re.I)
NOT_USABLE = re.compile(r"not installed|not wired|does not use the gateway", re.I)
LIMIT_RX = re.compile(r"(rate.?limit|too many requests|\b429\b|quota|usage limit|limit (reached|exceeded)|exceeded .{0,30}(limit|quota)|"
                      r"resource.?exhausted|overloaded|insufficient[_ ]quota|out of credits|try again later|"
                      r"all providers (are )?(cooling|exhausted|unavailable)|no (provider|model) available)", re.I)


def status_score(wired):
    w = (wired or "").lower()
    if w.startswith("verified"):
        s = 10.0
        if "tool use not tested" in w or "tool calls unit-tested only" in w:
            s -= 1.5
        return s
    if w.startswith("wired"):
        return 5.0 if "loops without finishing" not in w and "printed a tool call as text" not in w else 3.5
    if w.startswith("configured"):
        return 3.0
    if w.startswith("installed"):
        return 2.0
    return 0.0


def load_agents():
    p = os.path.join(ROOT, "config", "agents.json")
    try:
        return json.load(open(p, encoding="utf-8")).get("agents", [])
    except (OSError, ValueError):
        return []


def runnable(a):
    """Agents tools/agents.py can launch against the gateway (not editor plugins, not web-chat drivers, not uninstalled)."""
    if a.get("kind") == "editor" or a.get("gateway") is False:
        return False
    if a["id"] in ("openjarvis", "continue", "wtagent", "mercury", "aichat"):
        return False
    return not NOT_USABLE.search(a.get("wired", ""))


# ------------------------------------------------------------------ classification
REFERENCE_RX = re.compile(r"\b(described|specified|documented|defined|outlined|explained|listed|given)\s+in\s+(the\s+)?"
                          r"(readme|spec|docs?)(\.(md|rst|txt))?\b|\b(see|per|according to|following|as in)\s+(the\s+)?"
                          r"(readme|spec)(\.(md|rst|txt))?\b")


def repo_files(repo, limit=400):
    out = []
    if not repo or not os.path.isdir(repo):
        return out
    for dp, ds, fs in os.walk(repo):
        ds[:] = [d for d in ds if d not in (".git", "node_modules", "__pycache__", "venv", ".venv", "dist", "build",
                                             ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".next", "coverage")]
        for f in fs:
            out.append(os.path.relpath(os.path.join(dp, f), repo).replace(os.sep, "/"))
            if len(out) >= limit:
                return out
    return out


def classify(prompt, repo=None):
    """-> {task_type, scores, evidence, confidence_score, files}. Deterministic rules, no model."""
    low = (prompt or "").lower()
    # a README named as the specification ("described in README.md") is a reference, not the thing to edit
    low = REFERENCE_RX.sub(" (spec) ", low)
    scores, ev = {}, {}
    for t, w, rx in RULES:
        m = re.search(rx, low)
        if m:
            scores[t] = scores.get(t, 0) + w
            ev.setdefault(t, []).append(m.group(0)[:40])
    files = repo_files(repo)
    names = {os.path.basename(f).lower(): f for f in files}
    mentioned = [n for n in re.findall(r"[\w./-]+\.[a-z0-9]{1,5}\b", low) if n.split("/")[-1] in names or "." in n]
    mentioned_real = [names[n.split("/")[-1]] for n in mentioned if n.split("/")[-1] in names]
    hint_text = " ".join(mentioned)
    for rx, t, w in FILE_HINTS:
        if re.search(rx, hint_text):
            scores[t] = scores.get(t, 0) + w
            ev.setdefault(t, []).append("file hint: " + (re.search(rx, hint_text).group(0)))
    # if the prompt names a repo file, its extension counts too (e.g. "fix login.tsx")
    if mentioned_real:
        for rx, t, w in FILE_HINTS:
            if any(re.search(rx, f.lower()) for f in mentioned_real) and not any(e.startswith("file hint") for e in ev.get(t, [])):
                scores[t] = scores.get(t, 0) + w
                ev.setdefault(t, []).append("repo file: " + mentioned_real[0])
    # a failing/test word together with a test runner means a bug, not "write tests"
    if scores.get("bugfix", 0) >= 5 and re.search(r"\b(fail(s|ing|ed)?|broken|error)\b", low) and not re.search(r"\b(write|add|create|generate)\b.{0,25}\btests?\b", low):
        scores["tests"] = max(0, scores.get("tests", 0) - 5)
    # explain wins over bugfix/feature only when the prompt is a question-style request
    if scores.get("explain", 0) >= 7 and scores.get("bugfix", 0) < 10 and not re.search(r"\b(fix|implement|add|write|refactor)\b", low):
        scores["explain"] += 2
    # "review" must not beat a concrete action verb for tests/docs
    if not scores:
        return {"task_type": "other", "scores": {}, "evidence": [], "confidence_score": 0, "files": mentioned_real}
    # tie-break order: specific beats generic
    order = ["git/pr", "security", "tests", "bugfix", "refactor", "review", "docs", "explain", "devops", "data", "frontend", "backend", "feature"]
    best = max(scores, key=lambda t: (scores[t], -order.index(t) if t in order else -99))
    # generic domain words (frontend/backend) lose against an explicit action when the action scored near them
    actions = {t: scores[t] for t in ("bugfix", "feature", "refactor", "tests", "review", "explain", "docs", "git/pr", "security") if t in scores}
    if best in ("frontend", "backend", "devops", "data") and actions:
        a_best = max(actions, key=lambda t: actions[t])
        if actions[a_best] >= scores[best] - 1 and a_best in ("bugfix", "tests", "refactor", "review", "docs", "git/pr", "security", "explain"):
            best = a_best
    return {"task_type": best, "scores": scores, "evidence": ev.get(best, []), "confidence_score": scores.get(best, 0), "files": mentioned_real}


# ------------------------------------------------------------------ skills
_CAT = {}


def _catalogue():
    """(skills module, catalogue list), cached for the process (the UI server calls plan() on every chat message)."""
    import skills
    key = os.path.getmtime(os.path.join(skills.imported_dir(), "index.json")) if os.path.exists(os.path.join(skills.imported_dir(), "index.json")) else 0
    if _CAT.get("key") != key:
        _CAT["key"], _CAT["val"] = key, (skills, skills.catalogue())
    return _CAT["val"]


def pick_skills(task_type, prompt, confidence, n=2, catalogue=None, suggester=None):
    """-> list of {id, why, source, score}. Up to n. Empty when nothing matches well."""
    skills_mod, cat = catalogue if catalogue is not None else _catalogue()
    byid = {s["id"]: s for s in cat}
    out = []
    if confidence >= MIN_CURATED_SCORE:
        cands = list(CURATED.get(task_type, []))
        low0 = (prompt or "").lower()
        for types, rx, ids in UI_REFINE:
            if task_type in types and re.search(rx, low0) and any(i in byid for i in ids):
                cands = ids + cands
                break
        for sid in cands:
            if sid in byid and len(out) < 1:        # at most one curated skill; the second slot goes to a BM25 match
                out.append({"id": sid, "source": "curated", "score": None, "why": f"curated best skill for {task_type} tasks"})
    words = re.findall(r"[a-z0-9]+", (prompt or "").lower())
    if len(out) < n and len(words) >= SUGGEST_MIN_WORDS and SUGGEST_CATS.get(task_type):
        low = (prompt or "").lower()
        pool = []
        for s in cat:
            if not s.get("imported") or not s.get("coding_relevant"):
                continue
            plugin = s["plugin"]
            if plugin in VENDOR_WORDS:
                if not any(v in low for v in VENDOR_WORDS[plugin]):
                    continue
            elif plugin not in GENERIC_PLUGINS and not plugin.endswith("-security"):
                continue
            if s["category"] not in SUGGEST_CATS[task_type]:
                continue
            pool.append(s)
        sug = suggester or skills_mod.suggest
        for s in sug(prompt, n=4, items=pool):
            if s["score"] < SUGGEST_MIN_SCORE or any(o["id"] == s["id"] for o in out):
                continue
            if len(out) < n:
                out.append({"id": s["id"], "source": "bm25", "score": s["score"], "why": f"text match (BM25 {s['score']}) in a {s['category']} skill"})
    return out[:n]


# ------------------------------------------------------------------ agents ranking
def rank_agents(task_type, prompt, agents=None, n_files=0):
    agents = agents if agents is not None else load_agents()
    size = "multi" if (TYPE_SIZE.get(task_type) == "multi" or MULTI_FILE_RX.search(prompt or "") or n_files > 1) else "small"
    if task_type in ("tests", "docs", "review", "explain", "git/pr") and not MULTI_FILE_RX.search(prompt or ""):
        size = "small"
    prefs = AGENT_PREF[size]
    ranked = []
    for a in agents:
        if not runnable(a) and a["id"] != "aider":
            continue
        base = status_score(a.get("wired"))
        if a["id"] == "aider":
            base = max(base, 10.0)
        bonus = prefs.get(a["id"], 0)
        bench = a.get("score")
        why = [f"status '{(a.get('wired') or '?').split(':')[0].strip()[:20]}' ({base:g})"]
        total = base + bonus
        if bonus:
            why.append(f"{'multi-file' if size == 'multi' else 'small-edit'} preference +{bonus}")
        if isinstance(bench, (int, float)):
            # agents_bench records tasks passed out of 3 on the local 7B. Give measured results
            # enough weight to beat smoke-test-only status and task-type preference.
            if 0 <= bench <= 3 and a.get("bench_model") == "local-ollama:qwen2.5-coder:7b":
                delta = round((bench / 3.0 - 0.5) * 8.0, 2)
                total += delta
                why.append(f"7B bench {bench}/3 ({delta:+g})")
            else:
                total += bench / 10.0
                why.append(f"bench score {bench}")
        ranked.append({"id": a["id"], "name": a.get("name", a["id"]), "rank_score": round(total, 2), "reason": "; ".join(why)})
    ranked.sort(key=lambda r: (-r["rank_score"], r["id"]))
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
    return ranked


def plan(prompt, repo=None, catalogue=None, agents=None, suggester=None):
    c = classify(prompt, repo)
    sk = pick_skills(c["task_type"], prompt, c["confidence_score"], catalogue=catalogue, suggester=suggester)
    ag = rank_agents(c["task_type"], prompt, agents, n_files=len(c["files"]))
    top = ag[0] if ag else None
    verify = []
    if c["task_type"] == "frontend":
        try:
            m = json.load(open(os.path.join(ROOT, "config", "mcp.json"), encoding="utf-8"))
            if "playwright" in (m.get("servers") or m.get("mcpServers") or {}):
                verify = ["playwright (MCP): open the page and check it in a browser"]
        except (OSError, ValueError, AttributeError):
            pass
    reason = (f"type {c['task_type']} ({', '.join(c['evidence'][:3]) or 'no strong keyword'}); "
              f"skill: {', '.join(s['id'] for s in sk) or 'none (no good match)'}; agent: {top['id'] + ' - ' + top['reason'] if top else 'none available'}")
    return {"task_type": c["task_type"], "confidence_score": c["confidence_score"], "evidence": c["evidence"], "scores": c["scores"],
            "skills": sk, "skill": sk[0]["id"] if sk else "", "agents": ag, "agent": top["id"] if top else "", "reason": reason, "verify_with": verify}


# ------------------------------------------------------------------ prompt building
def est_tokens(s):
    return (len(s) + 3) // 4


def build_prompt(user_prompt, plan_, repo=None, budget=5500, ctx_fn=None, skill_builder=None):
    """Skill text (trimmed) + repo context + the user's task, kept under `budget` tokens (chars/4) so an 8k-context model fits.
    Shares: skills <= 40%, context <= 35%, the task itself is never cut (only hard-capped at 25%)."""
    task = user_prompt.strip()
    task_budget = est_tokens(task)
    cap_task = int(budget * 0.25)
    if task_budget > cap_task:
        task = task[: cap_task * 4] + "\n[task text cut to fit the context budget]"
        task_budget = est_tokens(task)
    left = max(0, budget - task_budget - 60)
    parts, info = [], {"skill_tokens": 0, "context_tokens": 0, "budget": budget, "skills": [], "context": ""}
    skills_ids = [s["id"] for s in plan_.get("skills", [])]
    if skills_ids and left > 400:
        build = skill_builder
        if build is None:
            import skills as sk
            build = sk.build_prompt
        share = int(left * 0.40) // len(skills_ids)
        for sid in skills_ids:
            try:
                text, i = build(sid, max(200, share))
            except (KeyError, OSError):
                continue
            parts.append(text)
            info["skill_tokens"] += est_tokens(text)
            info["skills"].append(sid)
        left -= info["skill_tokens"]
    if ctx_fn is None:
        ctx_fn = default_ctx
    if repo and left > 500:
        try:
            ctext = ctx_fn(repo, task, min(int(budget * 0.35), left - 100))
        except Exception as e:                # context is optional (index may need the embed model)
            ctext, info["context"] = "", f"skipped: {type(e).__name__}: {str(e)[:80]}"
        if ctext:
            parts.append(ctext)
            info["context_tokens"] = est_tokens(ctext)
            info["context"] = info["context"] or "ok"
    parts.append("--- TASK ---\n" + task)
    out = "\n\n".join(parts)
    info["total_tokens"] = est_tokens(out)
    return out, info


def default_ctx(repo, task, budget):
    import ctx
    fn = getattr(ctx, "context", None) or getattr(ctx, "build_context", None)
    if fn is None:
        return ""
    r = fn(repo, task, budget=budget) if fn is getattr(ctx, "build_context", None) else fn(repo, task, budget)
    return r[0] if isinstance(r, tuple) else (r or "")


# ------------------------------------------------------------------ running
ANSI_RX = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


def run_cmd(argv, cwd, env, timeout, runner=None, clean_env=False, live=None):
    """-> (returncode|None on timeout, output text). Output tail only.

    clean_env is for agent processes: they receive only the explicitly-built sandbox env,
    so unrelated provider keys and user config variables are not inherited.
    live: a callable that receives new output text every ~2 s while the agent runs (the engine's task log uses it,
    so the Tasks view shows progress instead of nothing until the agent exits). Defaults to on when KD_LIVE_AGENT=1.
    """
    if runner:
        return runner(argv, cwd, env, timeout)
    if live is None and os.environ.get("KD_LIVE_AGENT") == "1":
        live = _print_live
    e = {} if clean_env else dict(os.environ)
    e.update(env or {})
    # Output goes to a temp file, not a pipe: an agent's detached grandchild (OpenHands' runtime, for one) can keep a pipe
    # open after the agent is killed, and reading that pipe then blocks for hours (seen 2026-12-21: 16,387 s on a 900 s limit).
    # The agent writes through an append-mode handle and we read through a second handle, so reading never moves the
    # agent's write position (on Windows a child's inherited handle shares the parent's file pointer).
    import tempfile
    fd, path = tempfile.mkstemp(prefix="kd-agent-", suffix=".log")
    os.close(fd)
    writer, reader = open(path, "ab"), open(path, "rb")
    try:
        try:
            pr = subprocess.Popen(argv, cwd=cwd, env=e, stdout=writer, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        except OSError as ex:
            return 127, f"cannot start: {ex}"
        deadline = time.time() + timeout
        rc = None
        while True:
            try:
                rc = pr.wait(timeout=2 if live else max(0.1, deadline - time.time()))
                break
            except subprocess.TimeoutExpired:
                if live:
                    chunk = reader.read()
                    if chunk:
                        live(ANSI_RX.sub("", chunk.decode("utf-8", "replace")))
                if time.time() >= deadline:
                    kill_tree(pr.pid)
                    try:
                        pr.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        pass
                    rc = None
                    break
        if live:
            rest = reader.read()
            if rest:
                live(ANSI_RX.sub("", rest.decode("utf-8", "replace")))
        reader.seek(0, 2)
        size = reader.tell()
        reader.seek(max(0, size - 12000))
        out = reader.read().decode("utf-8", "replace")
    finally:
        writer.close(); reader.close()
        try:
            os.remove(path)
        except OSError:
            pass    # a detached grandchild may still hold it; the OS temp cleaner removes it later
    return rc, out[-6000:] if rc is not None else out[-3000:]


def _print_live(text):
    sys.stdout.write(text)
    sys.stdout.flush()


def kill_tree(pid):
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            pass
    else:
        try:
            os.killpg(os.getpgid(pid), 9)
        except OSError:
            pass


def classify_failure(rc, output, changed, tests_ok):
    """-> short reason string, or '' when the attempt is good."""
    if rc is None:
        return "timeout"
    if LIMIT_RX.search(output or ""):
        return "rate limit / quota message"
    if rc != 0:
        return f"crash (exit {rc})"
    if not changed:
        return "no file changes"
    if tests_ok is False:
        return "tests still fail"
    return ""


def git_run(*args, cwd, env=None):
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def attempt_agent(aid, final_prompt, repo, wt, test, env_git, model, timeout, before, runner=None, build_fn=None, test_runner=None):
    """Run one non-Aider agent in the worktree `wt`, commit the result, re-run the tests. Returns a result dict."""
    build = build_fn
    if build is None:
        import agents as AG
        build = AG.build
    argv, extra = build(aid, model, final_prompt)
    agent_env = dict(env_git)
    agent_env.update(extra)
    t0 = time.time()
    rc, out = run_cmd(argv, wt, agent_env, timeout, runner, clean_env=True)
    secs = round(time.time() - t0, 1)
    git_run("add", "-A", cwd=wt, env=env_git)
    if git_run("status", "--porcelain", cwd=wt, env=env_git)[1]:
        git_run("commit", "-m", f"ai: auto checkpoint AFTER ({aid})", cwd=wt, env=env_git)
    after = git_run("rev-parse", "HEAD", cwd=wt, env=env_git)[1]
    stat = git_run("diff", "--stat", before, after, cwd=wt, env=env_git)[1]
    tests_ok = None
    tail = ""
    if test and rc is not None:
        trc, tout = (test_runner(test, wt) if test_runner else _run_shell(test, wt, env_git))
        tests_ok = trc == 0
        tail = tout[-400:]
    why = classify_failure(rc, out, bool(stat), tests_ok)
    return {"agent": aid, "exit": rc, "seconds": secs, "changed": bool(stat), "diffstat": stat, "tests_passed": tests_ok,
            "failure": why, "ok": not why, "after": after[:10], "tail": (tail or out[-400:]).strip()}


def _run_shell(cmd, cwd, env=None):
    try:
        r = subprocess.run(cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True, timeout=600)   # user-typed test command in the throwaway worktree
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return None, "test timeout"


def attempt_aider(prompt, repo, test, model, timeout, runner=None, base="HEAD"):
    """Aider has its own safe runner (tools/agent.py): it makes its worktree, checkpoints and re-runs the tests itself."""
    argv = [sys.executable, "-u", os.path.join(HERE, "agent.py"), "--repo", repo, "--prompt", prompt, "--gateway", "--no-retrieval"]
    if test:
        argv += ["--test", test]
    if base and base != "HEAD":
        argv += ["--base", base]
    t0 = time.time()
    rc, out = run_cmd(argv, ROOT, {}, timeout, runner)
    summ = {}
    for line in (out or "").splitlines()[::-1]:
        if line.startswith("RESULT:"):
            try:
                summ = json.loads(line[7:])
            except ValueError:
                pass
            break
    changed, tests_ok = bool(summ.get("changed")), summ.get("tests_passed")
    why = classify_failure(rc, out, changed, tests_ok)
    return {"agent": "aider", "exit": rc, "seconds": round(time.time() - t0, 1), "changed": changed, "diffstat": summ.get("diffstat", ""),
            "tests_passed": tests_ok, "failure": why, "ok": not why, "branch": summ.get("branch", ""), "worktree": summ.get("worktree", ""),
            "merge": summ.get("merge", ""), "review": summ.get("review", ""), "tail": (out or "")[-400:].strip()}


def do(prompt, repo, test="", max_agents=3, model="auto", timeout=900, plan_=None, ctx_fn=None, runner=None, build_fn=None,
       aider_fn=None, dry_run=False, only_agents=None, out=print, base="HEAD"):
    """Plan, build the prompt, run agents in order with checkpoints and failover. Never merges."""
    import agent as A
    repo = A.validate_repo(repo)
    from common import resolve_test_cmd
    test = resolve_test_cmd(test, repo)   # untracked .venv etc. are not in the throwaway worktree
    p = plan_ or plan(prompt, repo)
    ranked = [r["id"] for r in p["agents"]]
    if only_agents:
        ranked = [a for a in only_agents if a in ranked] or list(only_agents)
    ranked = ranked[:max(1, max_agents)]
    final_prompt, pinfo = build_prompt(prompt, p, repo, ctx_fn=ctx_fn)
    out(f"task type : {p['task_type']}  ({', '.join(p['evidence'][:3]) or 'no strong keyword'})")
    out(f"skill(s)  : {', '.join(s['id'] + ' [' + s['source'] + ']' for s in p['skills']) or 'none (no good match)'}")
    out(f"agents    : {' > '.join(ranked)}  (failover order, max {max_agents})")
    out(f"prompt    : ~{pinfo['total_tokens']} tokens (skill {pinfo['skill_tokens']}, context {pinfo['context_tokens']}, budget {pinfo['budget']})")
    if dry_run:
        return {"plan": p, "prompt_info": pinfo, "attempts": [], "ok": False, "dry_run": True}
    attempts, winner = [], None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    _rc, base_sha = git_run("rev-parse", base or "HEAD", cwd=repo)
    base_sha = base_sha if _rc == 0 else ""      # the commit this turn started from: the diff shows only this turn's change
    for i, aid in enumerate(ranked):
        out(f"\n[{i + 1}/{len(ranked)}] trying {aid} ...")
        if aid == "aider":
            r = aider_fn(final_prompt, repo, test, model, timeout) if aider_fn else attempt_aider(final_prompt, repo, test, model, timeout, runner=runner, base=base)
        else:
            wt, branch = os.path.join(A.AI_HOME, "workspaces", f"{os.path.basename(repo)}-auto-{aid}-{stamp}"), f"ai/auto-{aid}-{stamp}"
            env_git = A.scrubbed_env(local_only=True, repo=repo)
            A.git("worktree", "add", "-b", branch, wt, base or "HEAD", cwd=repo, env=env_git)
            A.git("commit", "--allow-empty", "-m", "ai: checkpoint BEFORE auto task - " + prompt[:50], cwd=wt, env=env_git)
            before = A.git("rev-parse", "HEAD", cwd=wt, env=env_git)
            r = attempt_agent(aid, final_prompt, repo, wt, test, env_git, model, timeout, before, runner=runner, build_fn=build_fn)
            r.update({"branch": branch, "worktree": wt, "merge": f'git -C "{repo}" merge {branch}', "review": f'git -C "{repo}" diff HEAD...{branch}'})
            if not r["ok"]:       # reset to the BEFORE checkpoint so the next agent (or you) sees a clean tree
                git_run("reset", "--hard", before, cwd=wt, env=env_git)
                git_run("clean", "-fd", cwd=wt, env=env_git)
                r["reset_to"] = before[:10]
        attempts.append(r)
        out(f"    -> {'OK' if r['ok'] else 'FAILED: ' + r['failure']}  exit={r['exit']} {r['seconds']}s changed={r['changed']} tests={r['tests_passed']}")
        if r["ok"]:
            winner = r
            break
    res = {"plan": p, "prompt_info": pinfo, "attempts": attempts, "ok": bool(winner), "winner": winner["agent"] if winner else "",
           "skill": p["skill"], "agent": winner["agent"] if winner else (ranked[0] if ranked else ""), "task_type": p["task_type"],
           "branch": winner.get("branch", "") if winner else "", "base": base_sha}
    out("\n=== auto result ===")
    if winner:
        out(f"agent {winner['agent']} produced a diff{' and tests passed' if winner['tests_passed'] else ''}:")
        out(winner.get("diffstat") or "(no stat)")
        out("review : " + winner.get("review", ""))
        out("merge  : " + winner.get("merge", "") + "   (run it yourself; auto never merges)")
    else:
        out(f"no agent succeeded ({len(attempts)} tried). Last failure: {attempts[-1]['failure'] if attempts else 'none ran'}")
        for r in attempts:
            if r.get("review"):
                out(f"  kept for inspection: {r['agent']}: {r['review']}")
    out("RESULT:" + json.dumps({k: v for k, v in res.items() if k != "plan"} | {"plan_summary": {"task_type": p["task_type"], "skill": p["skill"], "agent": p["agent"], "reason": p["reason"]}}, default=str))
    return res


def main(argv=None):
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="automatic skill/agent selection and failover")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("plan")
    p1.add_argument("prompt")
    p1.add_argument("--repo", default=None)
    p2 = sub.add_parser("do")
    p2.add_argument("prompt")
    p2.add_argument("--repo", required=True)
    p2.add_argument("--test", default="")
    p2.add_argument("--max-agents", type=int, default=3)
    p2.add_argument("--model", default="auto")
    p2.add_argument("--timeout", type=int, default=900)
    p2.add_argument("--agents", default="", help="restrict/force the failover list, comma-separated ids (testing); normally leave empty")
    p2.add_argument("--dry-run", action="store_true")
    p2.add_argument("--base", default="HEAD", help="start from this commit or branch instead of HEAD")
    a = ap.parse_args(argv)
    if a.cmd == "plan":
        print(json.dumps(plan(a.prompt, a.repo), indent=1))
        return 0
    res = do(a.prompt, a.repo, a.test, a.max_agents, a.model, a.timeout, only_agents=[x for x in a.agents.split(",") if x] or None, dry_run=a.dry_run, base=a.base)
    return 0 if res.get("ok") or res.get("dry_run") else 1


if __name__ == "__main__":
    sys.exit(main())
