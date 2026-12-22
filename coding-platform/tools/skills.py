"""Agent-neutral skill loader: run any SKILL.md (skill folders) on ANY model the platform can reach.

A skill is a folder with SKILL.md (YAML-ish frontmatter: name, description; then instructions). Models only need
the text. This module finds skills and turns one into a system prompt, so it works with
the local Ollama models and every provider behind the gateway. Skills are plain text instructions, nothing here executes
a skill's helper scripts: run those yourself after reading them.

  python tools/skills.py list [--category X] [--search words] [--coding]
  python tools/skills.py show <name|id> [--budget TOKENS]
  python tools/skills.py suggest "task description"      (3 best skills, BM25, no model)
  python tools/skills.py import [--src DIR] [--dest DIR]  (copy skill folders as text; idempotent)
  python tools/skills.py stats
Skill folders are searched in <AI_HOME>\\skills\\*\\ (each may hold many skills) and <ROOT>\\skills\\.
Imported plugin skills live in <AI_HOME>\\skills\\imported\\<plugin>\\<skill>\\ with index.json; ids look like plugin:skill.
See docs/SKILLS.md.
"""
import hashlib, json, math, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import AI_HOME, ROOT  # noqa: E402

MAX_CHARS = 24000   # keeps a skill inside a small model's context (about 6k tokens); longer files are cut with a note


def search_roots():
    return [os.path.join(AI_HOME, "skills"), os.path.join(ROOT, "skills")]


def imported_dir():
    return os.path.join(AI_HOME, "skills", "imported")


def parse_frontmatter(text):
    """-> (meta dict, body). Handles `key: value` and folded `key: >-` blocks; no YAML dependency."""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    meta, key = {}, None
    for line in m.group(1).splitlines():
        kv = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if kv and not line.startswith(" "):
            key, val = kv.group(1), kv.group(2).strip()
            meta[key] = "" if val in (">", ">-", "|", "|-") else val.strip("\"'")
        elif key and line.strip():
            meta[key] = (meta[key] + " " + line.strip()).strip()
    return meta, m.group(2)


def discover():
    """Hand-written skills (everything under the search roots except the imported/ tree)."""
    found = {}
    for root in search_roots():
        if not os.path.isdir(root):
            continue
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in (".git", "node_modules", "tests", "__pycache__", "imported"))
            if "SKILL.md" in files:
                p = os.path.join(dirpath, "SKILL.md")
                try:
                    meta, _ = parse_frontmatter(open(p, encoding="utf-8").read())
                except OSError:
                    continue
                name = meta.get("name") or os.path.basename(dirpath)
                found.setdefault(name, {"name": name, "description": meta.get("description", ""), "path": p})
    return sorted(found.values(), key=lambda s: s["name"])


# ---------------------------------------------------------------- categorising

# plugins whose skills are about a non-coding domain (finance, legal, marketing...). Category "other".
OTHER_DOMAIN = {
    "windsor-ai": "marketing", "searchfit-seo": "marketing", "social-media-skills": "marketing", "marketing": "marketing",
    "dataslayer-marketing-skills": "marketing", "datafluxor": "marketing", "brightdata-plugin": "web-data",
    "datarails-financeos": "finance", "equity-research": "finance", "market-researcher": "finance", "model-builder": "finance",
    "finance": "finance", "bigdata-com": "finance", "datasinking": "finance", "privco-data": "finance",
    "sales": "sales", "small-business": "business", "neonpanel": "business", "product-management": "product",
    "legal": "legal", "law-student": "legal", "data-protection": "legal", "education-agent-skills": "education",
    "study-desk": "education", "teach-me": "education", "bio-research": "science", "geoai": "science",
    "research-integrity": "science", "dataceva-us-layoff-notices": "business",
    "rankedin": "career", "postiz": "marketing", "meshy-3d-agent": "3d", "minecraft-modding": "games",
    "humanize-writing": "writing", "humanizer": "writing", "enterprise-search": "business", "image-generation": "media",
    "image-deep-research": "media", "animation-studio": "media", "runway-api": "media", "watch-video": "media",
    "local-whisper": "media", "dataflows-sms": "business", "datafrey": "data", "sysml-copilot": "engineering-systems",
    "jgs-magic-sysmlv1-read-skills": "engineering-systems", "wix": "web-platform", "reverse-engineering": "security",
}
# plugins that are coding/engineering work: planning/docs/design/data skills there count as coding_relevant
CODING_PLUGINS = {
    "superpowers", "engineering", "feature-dev", "mattpocock-skills", "coding-skills", "backend-design", "code-review",
    "zizi-skills", "plugin-dev", "hookify", "senior-engineering-partner", "codex-review", "frontend-design", "vercel",
    "expo", "neon", "caveman", "fastly-agent-toolkit", "swiftui-app-design",
    "swiftui-macos-skill", "mobile-app-design", "website-design", "ui-consistency", "shopify-app-builder", "slack",
    "skill-creator", "prompt-design", "twilio-developer-kit", "databricks", "dominodatalab", "mlflow", "datahub-skills",
}
# (category, name-weight words, description words). Matched on word stems; first matching rule wins by score.
CATEGORY_WORDS = {
    "debugging": "debug debugging bug bugs diagnose diagnosing troubleshoot troubleshooting root-cause incident regression crash error stacktrace failure",
    "testing": "test tests testing tdd unit e2e coverage mutation fixture mock playwright jest pytest qa verification verify",
    "review": "review reviewer audit lint critique refactor refactoring simplify smell quality merge conflict pull-request pr diff",
    "design": "design ux ui frontend css html react component components tailwind layout typography accessibility a11y figma polaris swiftui animation motion visual theme",
    "backend": "backend api apis database sql schema migration query endpoint postgres rest graphql auth idempotency queue cache server index orm",
    "devops": "deploy deployment ci cd docker kubernetes terraform infra infrastructure pipeline monitoring observability release git github gitlab build cli",
    "data": "data analytics dataset dashboard etl spark warehouse bigquery notebook pandas visualization statistics ml model experiment",
    "planning": "plan planning brainstorm brainstorming spec requirements roadmap architecture strategy scope estimate breakdown workflow design-doc",
    "docs": "documentation docs readme changelog adr writing explain tutorial comment guide handover",
    "coding": "code coding implement implementation function class library sdk typescript python javascript rust go java refactor algorithm program programming develop developer pattern complexity compiler",
}
CODING_CATS = {"coding", "debugging", "testing", "review", "backend", "devops"}
CODE_WORDS = set("code coding developer programming typescript python javascript rust golang java sdk api function class refactor test tests testing debug bug compiler git repository repo build deploy database sql schema backend frontend react css html component library framework cli".split())


STOP = set("a an the and or of to in on for with is are be this that it its as at by from use used using when user wants want need needs any all not do does how what which you your can will should skill".split())


def _tokens(text):
    out = []
    for w in re.findall(r"[a-z0-9][a-z0-9+#-]*", (text or "").lower()):
        if w in STOP:
            continue
        out.append(w)
        if "-" in w:
            out.extend(p for p in w.split("-") if p)
    return [_stem(w) for w in out]


def _stem(w):
    for suf in ("ing", "es", "s", "ed"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            w = w[: -len(suf)]
            break
    return w[:-1] if len(w) > 4 and w.endswith("e") else w      # execute / executing -> execut


_CAT_STEMS = {c: {_stem(w) for w in ws.split()} for c, ws in CATEGORY_WORDS.items()}
_CODE_STEMS = {_stem(w) for w in CODE_WORDS}


def categorise(name, description, plugin=""):
    """-> (category, coding_relevant, domain). Deterministic keyword scoring; name words count triple."""
    if plugin in OTHER_DOMAIN:
        cat, dom = "other", OTHER_DOMAIN[plugin]
        hits = sum(1 for t in _tokens(name + " " + description) if t in _CODE_STEMS)
        return cat, hits >= 3 and dom in ("data", "web-data", "engineering-systems", "security", "web-platform"), dom
    nt, dt = _tokens(name), _tokens(description)
    scores = {}
    for c, stems in _CAT_STEMS.items():
        sc = 3 * sum(1 for t in nt if t in stems) + sum(1 for t in dt if t in stems)
        if sc:
            scores[c] = sc
    # 'coding' is a weak catch-all: only wins when nothing more specific scores at least as well
    if scores:
        best = max(scores, key=lambda c: (scores[c] - (0.5 if c == "coding" else 0), c != "coding"))
    else:
        best = "other"
    code_hits = sum(1 for t in nt + dt if t in _CODE_STEMS)
    rel = best in CODING_CATS or (plugin in CODING_PLUGINS and best != "other") or code_hits >= 2 and best in ("design", "planning", "docs", "data", "other")
    if best == "design" and plugin not in CODING_PLUGINS and code_hits < 2:
        rel = False
    return best, bool(rel), ""


# ---------------------------------------------------------------- importer

TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".toml"}
SCRIPT_EXT = {".py", ".sh", ".bash", ".exe", ".bat", ".cmd", ".ps1", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".dll", ".so", ".jar", ".com", ".vbs"}
REF_FILE_CAP = 60 * 1024      # per reference file
REF_TOTAL_CAP = 300 * 1024    # per skill
SKIP_DIRS = {".git", "node_modules", "__pycache__"}


def _slug(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s or "").strip("-.") or "x"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _read_text(path):
    try:
        return open(path, "rb").read()
    except OSError:
        return None


def find_source_skills(src):
    """Yield (plugin_name, skill_dir) for every SKILL.md under src. Plugin = nearest ancestor with a .<name>-plugin/plugin.json manifest
    (else the first folder under src)."""
    out = []
    for dirpath, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        if "SKILL.md" not in files:
            continue
        p, plugin = dirpath, None
        while len(p) > len(os.path.dirname(src)) and p != os.path.dirname(p):
            pj = next((os.path.join(p, d, "plugin.json") for d in sorted(os.listdir(p)) if d.startswith(".") and d.endswith("-plugin")
                       and os.path.isfile(os.path.join(p, d, "plugin.json"))), "") if os.path.isdir(p) else ""
            if pj:
                try:
                    plugin = json.load(open(pj, encoding="utf-8")).get("name")
                except (OSError, ValueError):
                    plugin = None
                if plugin:
                    break
            p = os.path.dirname(p)
        if not plugin:
            rel = os.path.relpath(dirpath, src).split(os.sep)
            plugin = rel[0] if rel and rel[0] != "." else "misc"
        out.append((_slug(plugin), dirpath))
    return sorted(out, key=lambda t: (t[0], t[1]))


def import_skills(src, dest=None, dry_run=False):
    """Copy every SKILL.md (+ small text references) from src into dest/<plugin>/<skill>/ and write dest/index.json.
    Text only: scripts and binaries are never copied or executed, they are listed as scripts. Idempotent (unchanged files are
    not rewritten, index is deterministic). Returns the index dict."""
    dest = dest or imported_dir()
    entries, seen_key, seen_hash = {}, {}, {}
    duplicates = []
    srcs = src if isinstance(src, (list, tuple)) else [src]
    for plugin, sdir in [x for one in srcs for x in find_source_skills(one)]:
        raw = _read_text(os.path.join(sdir, "SKILL.md"))
        if raw is None:
            continue
        text = raw.decode("utf-8", "replace")
        meta, _ = parse_frontmatter(text)
        name = meta.get("name") or os.path.basename(sdir)
        key = (plugin, _slug(name).lower())
        h = _sha(raw)
        ch = _sha((meta.get("description", "") + "\n" + parse_frontmatter(text)[1].strip()).encode("utf-8"))   # same content under another name
        if key in seen_key or (plugin, ch) in seen_hash:
            duplicates.append({"id": f"{plugin}:{name}", "path": sdir, "same_as": seen_key.get(key) or seen_hash[(plugin, ch)]})
            continue
        sid = f"{plugin}:{_slug(name)}"
        seen_key[key] = seen_hash[(plugin, ch)] = sid
        refs, scripts, total = [], [], 0
        for dp, ds, fs in os.walk(sdir):
            ds[:] = sorted(d for d in ds if d not in SKIP_DIRS)
            for f in sorted(fs):
                if dp == sdir and f == "SKILL.md":
                    continue
                full = os.path.join(dp, f)
                rel = os.path.relpath(full, sdir).replace(os.sep, "/")
                ext = os.path.splitext(f)[1].lower()
                if ext in SCRIPT_EXT:
                    scripts.append(rel)
                elif ext in TEXT_EXT:
                    try:
                        sz = os.path.getsize(full)
                    except OSError:
                        continue
                    if sz <= REF_FILE_CAP and total + sz <= REF_TOTAL_CAP:
                        refs.append(rel)
                        total += sz
        cat, rel_flag, domain = categorise(name, meta.get("description", ""), plugin)
        entries[sid] = {"id": sid, "name": name, "description": meta.get("description", ""), "plugin": plugin,
                        "category": cat, "domain": domain, "coding_relevant": rel_flag, "source": sdir, "sha256": h,
                        "chars": len(text), "references": refs, "scripts": scripts,
                        "scripts_note": "has scripts (not executed)" if scripts else "", "dir": f"{plugin}/{_slug(name)}"}
        if not dry_run:
            odir = os.path.join(dest, plugin, _slug(name))
            _write_if_changed(os.path.join(odir, "SKILL.md"), raw)
            for r in refs:
                b = _read_text(os.path.join(sdir, *r.split("/")))
                if b is not None:
                    _write_if_changed(os.path.join(odir, *r.split("/")), b)
    index = {"skills": [entries[k] for k in sorted(entries)], "duplicates_skipped": duplicates}
    if not dry_run:
        os.makedirs(dest, exist_ok=True)
        _write_if_changed(os.path.join(dest, "index.json"), (json.dumps(index, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    return index


def _write_if_changed(path, data):
    try:
        if os.path.isfile(path) and open(path, "rb").read() == data:
            return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def import_summary(index):
    per, coding = {}, {}
    for s in index["skills"]:
        per[s["plugin"]] = per.get(s["plugin"], 0) + 1
        coding[s["plugin"]] = coding.get(s["plugin"], 0) + (1 if s["coding_relevant"] else 0)
    return {"total": len(index["skills"]), "coding_relevant": sum(coding.values()), "plugins": len(per),
            "duplicates_skipped": len(index["duplicates_skipped"]),
            "with_scripts": sum(1 for s in index["skills"] if s["scripts"]), "per_plugin": per, "per_plugin_coding": coding}


# ---------------------------------------------------------------- catalogue (imported + hand-written)

def load_index():
    p = os.path.join(imported_dir(), "index.json")
    try:
        return json.load(open(p, encoding="utf-8"))["skills"]
    except (OSError, ValueError, KeyError):
        return []


def catalogue():
    """All skills as dicts with id/name/description/category/plugin/coding_relevant/path."""
    out = []
    for s in discover():
        cat, rel, dom = categorise(s["name"], s["description"], "")
        out.append({"id": s["name"], "name": s["name"], "description": s["description"], "category": cat, "plugin": "local",
                    "coding_relevant": rel, "path": s["path"], "imported": False})
    base = imported_dir()
    for e in load_index():
        out.append({"id": e["id"], "name": e["name"], "description": e["description"], "category": e["category"],
                    "plugin": e["plugin"], "coding_relevant": e["coding_relevant"], "domain": e.get("domain", ""),
                    "path": os.path.join(base, *e["dir"].split("/"), "SKILL.md"), "imported": True,
                    "scripts": e.get("scripts", []), "references": e.get("references", [])})
    return out


def list_skills(category=None, search=None, coding=False):
    items = catalogue()
    if category:
        items = [s for s in items if s["category"] == category]
    if coding:
        items = [s for s in items if s["coding_relevant"]]
    if search:
        words = set(_tokens(search))
        items = [s for s in items if words & set(_tokens(s["id"] + " " + s["name"] + " " + s["description"]))] if words else items
        items = [s for s in items if all(w in set(_tokens(s["id"] + " " + s["name"] + " " + s["description"])) for w in words)] or items
    return sorted(items, key=lambda s: s["id"])


def resolve(ref):
    """Find a skill by id ('plugin:skill'), 'plugin/skill', or bare name. Hand-written first; a bare name shared by several
    imported skills picks a coding-relevant one, then the alphabetically first id."""
    items = catalogue()
    r = (ref or "").strip()
    for key in (lambda s: s["id"] == r, lambda s: s["id"].lower() == r.lower(),
                lambda s: s["id"].lower() == r.lower().replace("/", ":", 1), lambda s: s["name"] == r,
                lambda s: s["name"].lower() == r.lower() or s["id"].split(":")[-1].lower() == r.lower()):
        hit = sorted((s for s in items if key(s)), key=lambda s: (s["imported"], not s["coding_relevant"], s["id"]))
        if hit:
            return hit[0]
    raise KeyError(ref)


# ---------------------------------------------------------------- trimming

def est_tokens(text):
    return (len(text) + 3) // 4


_CORE = re.compile(r"\b(rule|rules|principle|principles|iron law|must|never|always|checklist|process|steps?|workflow|when to use|overview|"
                   r"core|red flags?|anti-?patterns?|guidelines?|instructions?|protocol|output|format|procedure|summary)\b", re.I)


def _sections(body):
    """Split body into [(heading, text)]; text includes its heading line. Headings inside ``` fences are ignored."""
    secs, cur_h, cur, fence = [], "", [], False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and re.match(r"^#{1,4}\s+\S", line):
            if cur or cur_h:
                secs.append((cur_h, "\n".join(cur)))
            cur_h, cur = line.strip("# ").strip(), [line]
        else:
            cur.append(line)
    secs.append((cur_h, "\n".join(cur)))
    return secs


def trim_skill(text, budget_tokens=2000):
    """Fit a skill into budget_tokens (chars/4 estimate). Keeps frontmatter name+description, then the opening section, then
    the sections that look like core rules (by heading/content words, earlier ones first), then as many others as fit.
    Dropped sections are listed by heading so the model knows what exists. Returns (text, info)."""
    meta, body = parse_frontmatter(text)
    budget = max(200, budget_tokens) * 4
    head = f"name: {meta.get('name', '')}\ndescription: {meta.get('description', '')}\n---\n"
    if len(head) + len(body) <= budget:
        return head + body.strip(), {"trimmed": False, "tokens": est_tokens(head + body), "omitted": []}
    secs = _sections(body)
    left = budget - len(head) - 160          # reserve room for the omitted-sections note
    chosen, omitted = {}, []
    order = list(range(len(secs)))
    def score(i):
        h, t = secs[i]
        sc = 10 if i == 0 else 0
        sc += 6 * len(_CORE.findall(h)) + min(5, len(_CORE.findall(t[:600])))
        sc -= i * 0.05
        return -sc
    for i in sorted(order, key=score):
        t = secs[i][1]
        if len(t) + 1 <= left:
            chosen[i] = t
            left -= len(t) + 1
        elif left > 400 and i not in chosen and (not chosen or i == 0 or score(i) < -3):
            cut = t[: left].rsplit("\n", 1)[0]
            chosen[i] = cut + "\n[...section cut...]"
            left = 0
        else:
            omitted.append(secs[i][0] or "(intro)")
    note = ("\n\n[Trimmed to fit the context budget. Sections left out: " + "; ".join(h for h in omitted if h)[:600] + "]") if omitted else ""
    out = head + "\n".join(chosen[i] for i in sorted(chosen)).strip() + note
    return out, {"trimmed": True, "tokens": est_tokens(out), "omitted": [h for h in omitted if h]}


PREAMBLE = ("You are running the skill '{name}'. Follow its instructions exactly. You have no special tools: "
            "where the skill mentions running a script or opening a file, say what the user should run or paste "
            "instead of pretending you did it. Never invent sources, numbers or quotes.\n\n")


def build_prompt(ref, budget_tokens=6000):
    """System prompt for skill `ref`, trimmed to budget_tokens. Returns (prompt, info)."""
    s = resolve(ref)
    text = open(s["path"], encoding="utf-8", errors="replace").read()
    trimmed, info = trim_skill(text, budget_tokens)
    info.update({"id": s["id"], "budget_tokens": budget_tokens, "scripts": s.get("scripts", [])})
    return PREAMBLE.format(name=s["name"]) + f"--- SKILL: {s['name']} ---\n{trimmed}", info


# ---------------------------------------------------------------- suggest (BM25, no model)

# --- suggest tuning (v2) ---
# plugin priority for coding work (multiplier on top of the coding_relevant nudge)
PRIORITY = {"superpowers": 1.35, "mattpocock-skills": 1.3, "engineering": 1.3, "backend-design": 1.3, "coding-skills": 1.25,
            "feature-dev": 1.25, "code-review": 1.25, "frontend-design": 1.25, "taste-skill": 1.25, "impeccable": 1.25, "emil": 1.2,
            "zizi-skills": 1.1}
# product/platform-specific plugins: down-weighted unless the task names the platform (alias words)
SPECIFIC = {"aws-data-analytics": "aws amazon redshift glue mwaa msk flink", "databricks": "databricks spark lakeflow unity",
            "oracle-ai-data-platform-workbench-engineer-agent": "oracle aidp", "oracle-ai-data-platform-workbench-spark-connectors": "oracle aidp",
            "twilio-developer-kit": "twilio sms sendgrid whatsapp", "shopify-app-builder": "shopify polaris liquid", "wix": "wix",
            "windsor-ai": "windsor", "vercel": "vercel nextjs next.js", "neon": "neon", "datahub-skills": "datahub", "datahub-cloud": "datahub",
            "dominodatalab": "domino", "expo": "expo eas", "brightdata-plugin": "bright brightdata scrape", "zyte-web-data": "zyte scrapy",
            "fastly-agent-toolkit": "fastly", "ui-color-palette": "palette gitlab glab figma", "miro": "miro", "slack": "slack",
            "datarobot-agent-skills": "datarobot", "netsuite-suitecloud": "netsuite suitescript", "snowflake-cortex-code": "snowflake cortex",
            "agentui-tools": "agentui", "mlflow": "mlflow", "analytics-office": "analytics", "analytics-skills": "analytics",
            "design-superpowers": "figma", "figma": "figma", "pdf-viewer": "pdf", "sysml-copilot": "sysml", "geoai": "geo gis",
            "hookify": "hookify hook", "plugin-dev": "plugin", "skill-creator": "skill", "wix-": "wix"}
SPECIFIC_PENALTY = 0.4
# related words (stemmed on load); a query word also pulls in its group at half weight
SYNONYMS = [
    "debug bug diagnose diagnosing fail failing failure crash error broken regression root-cause troubleshoot exception",
    "test tests testing pytest unit spec coverage tdd assert",
    "review audit critique inspect pr merge",
    "plan planning roadmap spec breakdown",
    "refactor cleanup simplify complexity coupling restructure debt",
    "slow performance latency optimize optimization speed throughput",
    "security vulnerability vulnerabilities auth authentication authorization injection hardening",
    "database db sql query schema migration postgres",
    "ui ux frontend landing page layout polished component",
    "animation animate motion transition",
    "document documentation docs readme",
    "deploy release production ship rollout",
    "incident outage down postmortem",
]
_SYN = {}
for _g in SYNONYMS:
    _st = [_stem(w) for w in _g.split()]
    for _w in _st:
        _SYN.setdefault(_w, set()).update(x for x in _st if x != _w)


def _plugin_named(plugin, qset):
    alias = SPECIFIC.get(plugin) or ("security" if plugin.endswith("-security") else None)
    if alias is None and plugin in OTHER_DOMAIN:
        alias = plugin.replace("-", " ") + " " + OTHER_DOMAIN[plugin]
    if alias is None:
        return True
    return any(_stem(w) in qset for w in alias.split())


def suggest(task, n=3, coding_only=False, items=None):
    """Top-n skills for a task description (no model). BM25 (k1=1.5, b=0.75) over name (x3) + description + plugin words, with
    stopwords removed, stemming, a small synonym layer (query words also pull in related words at 0.5 weight), a x1.15 nudge for
    coding-relevant skills, a plugin priority list for coding work (PRIORITY), and a x0.4 penalty for platform/domain-specific
    plugins (aws, twilio, shopify, finance, education, ...) unless the task names that platform or domain.
    Returns the catalogue dicts plus `score`."""
    items = items if items is not None else catalogue()
    if coding_only:
        items = [s for s in items if s["coding_relevant"]]
    imported_names = {s["name"] for s in items if s.get("imported")}
    items = [s for s in items if s.get("imported", True) or s["name"] not in imported_names]   # a local copy of an imported skill is not a second hit
    docs = [(_tokens(s["name"]) * 3 + _tokens(s["description"]) + _tokens(s["id"].split(":")[0])) for s in items]
    base = list(dict.fromkeys(_tokens(task)))
    if not docs or not base:
        return []
    q = {t: 1.0 for t in base}
    for t in base:
        for r in _SYN.get(t, ()):
            q.setdefault(r, 0.5)
    qset = set(base)
    N = len(docs)
    avg = sum(len(d) for d in docs) / N or 1
    df = {}
    for d in docs:
        for t in set(d):
            df[t] = df.get(t, 0) + 1
    scored = []
    for s, d in zip(items, docs):
        tf = {}
        for t in d:
            tf[t] = tf.get(t, 0) + 1
        sc = 0.0
        for t, w in q.items():
            if t in tf:
                idf = math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5))
                sc += w * idf * tf[t] * 2.5 / (tf[t] + 1.5 * (0.25 + 0.75 * len(d) / avg))
        if sc > 0:
            mult = (1.15 if s["coding_relevant"] else 1.0) * PRIORITY.get(s["plugin"], 1.0)
            if not _plugin_named(s["plugin"], qset):
                mult *= SPECIFIC_PENALTY
            scored.append((sc * mult, s["id"], s))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [dict(s, score=round(sc, 3)) for sc, _, s in scored[:n]]


def load(name, budget_tokens=None):
    """Return the system prompt for skill `name` (hand-written name, imported id 'plugin:skill', or unique bare name).
    Raises KeyError if unknown. Imported skills are trimmed to the token budget (default 6000 = the old 24000-char cap)."""
    for s in discover():
        if s["name"] == name:
            text = open(s["path"], encoding="utf-8").read()
            meta, body = parse_frontmatter(text)
            note = ""
            if len(body) > MAX_CHARS:
                body, note = body[:MAX_CHARS], "\n\n[Skill text was cut to fit the context window.]"
            return (PREAMBLE.format(name=s["name"]) + f"--- SKILL: {s['name']} ---\n{body.strip()}{note}")
    prompt, _ = build_prompt(name, budget_tokens or MAX_CHARS // 4)
    return prompt


def _arg(args, flag, default=None):
    if flag in args:
        i = args.index(flag)
        if i + 1 < len(args):
            v = args[i + 1]
            del args[i:i + 2]
            return v
    return default


if __name__ == "__main__":
    a = sys.argv[1:]
    cmd = a.pop(0) if a else "list"
    if cmd == "list":
        cat, q, coding = _arg(a, "--category"), _arg(a, "--search"), "--coding" in a
        rows = list_skills(cat, q, coding)
        for s in rows:
            print(f"{s['id'][:44]:44} {s['category'][:9]:9} {'C' if s['coding_relevant'] else ' '} {s['description'][:80]}")
        print(f"[{len(rows)} skills]", file=sys.stderr)
    elif cmd == "show" and a:
        budget = _arg(a, "--budget")
        print(load(a[0], int(budget) if budget else None))
        try:
            sc = resolve(a[0]).get("scripts")
            if sc:
                print(f"\n[has scripts (not executed): {', '.join(sc)}]")
        except KeyError:
            pass
    elif cmd == "suggest" and a:
        for s in suggest(" ".join(a)):
            print(f"{s['score']:6.2f}  {s['id']:44} {s['category']:9} {s['description'][:70]}")
    elif cmd == "import":
        # default roots: KD_SKILL_ROOTS (;-separated), else one folder per line in ai/skills/roots.txt (local, not in git), plus ai/skills/sources
        rf = os.path.join(os.path.dirname(imported_dir()), "roots.txt")
        listed = [x.strip() for x in open(rf, encoding="utf-8").read().splitlines() if x.strip()] if os.path.isfile(rf) else []
        default = os.environ.get("KD_SKILL_ROOTS") or ";".join(listed + [os.path.join(os.path.dirname(imported_dir()), "sources")])
        src = _arg(a, "--src", default)
        src = [x for x in src.split(";") if x and os.path.isdir(x)]
        dest = _arg(a, "--dest")
        idx = import_skills(src, dest)
        sm = import_summary(idx)
        print(f"imported {sm['total']} skills from {sm['plugins']} plugins; coding_relevant={sm['coding_relevant']}; "
              f"duplicates skipped={sm['duplicates_skipped']}; with scripts (not copied)={sm['with_scripts']}")
        for p in sorted(sm["per_plugin"]):
            print(f"  {p:48} {sm['per_plugin'][p]:4}  coding {sm['per_plugin_coding'][p]}")
    elif cmd == "stats":
        c = {}
        for s in catalogue():
            c.setdefault(s["category"], [0, 0])
            c[s["category"]][0] += 1
            c[s["category"]][1] += 1 if s["coding_relevant"] else 0
        for k in sorted(c):
            print(f"{k:10} {c[k][0]:5}  coding_relevant {c[k][1]}")
    else:
        print(__doc__)
