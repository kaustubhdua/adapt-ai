"""Repository intelligence without sending the repo to a model: symbols, imports, dependency graph, tests, API endpoints,
change impact and git hotspots. Python is parsed with the standard `ast` module; JavaScript/TypeScript with careful
regexes (no tree-sitter dependency yet: see docs). Reuses tools/ctx.py's file walker, so ignore rules and the secret-file
filter are the same as for code search.

  python tools/repo_intel.py summary <repo>
  python tools/repo_intel.py find <repo> <symbol>          # definitions and references
  python tools/repo_intel.py impact <repo> <file> [...]    # files and tests affected by changing these files
  python tools/repo_intel.py endpoints <repo>
  python tools/repo_intel.py tests <repo>
  python tools/repo_intel.py hotspots <repo> [--days 180]
"""
import argparse, ast, json, os, re, subprocess, sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ctx  # noqa: E402

JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
JS_DEF = re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\*?\s+([A-Za-z_$][\w$]*)|class\s+([A-Za-z_$][\w$]*)|"
                    r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)", re.M)
JS_IMPORT = re.compile(r"""(?:import\s[^'"]*?from\s*|import\s*\(\s*|require\s*\(\s*)['"]([^'"]+)['"]""")
JS_ROUTE = re.compile(r"""\b(?:app|router|server)\.(get|post|put|patch|delete|all)\s*\(\s*['"`]([^'"`]+)['"`]""", re.I)
PY_ROUTE_DECOS = {"get", "post", "put", "patch", "delete", "route", "api_route", "websocket"}
TEST_FILE = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(test|spec)\.(js|jsx|ts|tsx|mjs))$")


def _rel(repo, p):
    return os.path.relpath(p, repo).replace("\\", "/")


def _py(rel, text):
    out = {"defs": [], "imports": [], "endpoints": [], "tests": [], "names": set()}
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            out["defs"].append({"name": node.name, "kind": kind, "line": node.lineno})
            if kind == "function" and node.name.startswith("test"):
                out["tests"].append({"name": node.name, "line": node.lineno})
            for d in getattr(node, "decorator_list", []):
                f = d.func if isinstance(d, ast.Call) else None
                if f is not None and isinstance(f, ast.Attribute) and f.attr in PY_ROUTE_DECOS and d.args and \
                        isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str):
                    methods = f.attr.upper() if f.attr not in ("route", "api_route") else "ANY"
                    for kw in d.keywords:
                        if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                            methods = ",".join(str(e.value) for e in kw.value.elts if isinstance(e, ast.Constant))
                    out["endpoints"].append({"method": methods, "path": d.args[0].value, "handler": node.name, "line": node.lineno})
        elif isinstance(node, ast.Import):
            out["imports"] += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            out["imports"].append("." * node.level + node.module)
        elif isinstance(node, ast.ImportFrom):
            out["imports"] += ["." * node.level + a.name for a in node.names]
        elif isinstance(node, ast.Name):
            out["names"].add(node.id)
        elif isinstance(node, ast.Attribute):
            out["names"].add(node.attr)
    return out


def _js(rel, text):
    defs = []
    for m in JS_DEF.finditer(text):
        name = next(g for g in m.groups() if g)
        defs.append({"name": name, "kind": "class" if m.group(2) else "function", "line": text.count("\n", 0, m.start()) + 1})
    tests = [{"name": m.group(2), "line": text.count("\n", 0, m.start()) + 1}
             for m in re.finditer(r"""\b(it|test)\s*\(\s*['"`]([^'"`]+)['"`]""", text)]
    eps = [{"method": m.group(1).upper(), "path": m.group(2), "handler": "", "line": text.count("\n", 0, m.start()) + 1}
           for m in JS_ROUTE.finditer(text)]
    return {"defs": defs, "imports": JS_IMPORT.findall(text), "endpoints": eps, "tests": tests,
            "names": set(re.findall(r"[A-Za-z_$][\w$]*", text))}


def _resolve(repo_files, rel, imp):
    """Map an import to a file in this repo, or None for third-party/stdlib."""
    base = os.path.dirname(rel)
    if rel.endswith(".py"):
        dots = len(imp) - len(imp.lstrip("."))
        mod = imp.lstrip(".").replace(".", "/")
        parts = base.split("/") if base else []
        # absolute imports: try the repo root, the file's own folder and each folder above it (scripts and tests often
        # put a parent folder on sys.path, as tools/tests does with tools/)
        roots = [base] if dots else [""] + ["/".join(parts[:i]) for i in range(len(parts), 0, -1)]
        if dots > 1:
            roots = ["/".join(base.split("/")[: max(0, len(base.split("/")) - (dots - 1))])]
        for r in roots:
            for cand in (f"{r}/{mod}.py" if r else f"{mod}.py", f"{r}/{mod}/__init__.py" if r else f"{mod}/__init__.py"):
                cand = cand.lstrip("/")
                if cand in repo_files:
                    return cand
        return None
    if not imp.startswith("."):
        return None
    path = os.path.normpath(os.path.join(base, imp)).replace("\\", "/")
    for cand in [path] + [path + e for e in JS_EXT] + [f"{path}/index{e}" for e in JS_EXT]:
        if cand in repo_files:
            return cand
    return None


def build(repo):
    repo = os.path.realpath(repo)
    files = {}
    for p in ctx.iter_files(repo):
        rel = _rel(repo, p)
        if not rel.endswith((".py",) + JS_EXT):
            continue
        text = ctx.read_text(p)
        if text is None:
            continue
        files[rel] = _py(rel, text) if rel.endswith(".py") else _js(rel, text)
    names = set(files)
    deps = {rel: sorted({d for d in (_resolve(names, rel, i) for i in f["imports"]) if d and d != rel}) for rel, f in files.items()}
    rdeps = defaultdict(set)
    for a, ds in deps.items():
        for d in ds:
            rdeps[d].add(a)
    return {"repo": repo, "files": files, "deps": deps, "rdeps": {k: sorted(v) for k, v in rdeps.items()}}


def find(intel, symbol):
    defs = [{"file": f, **d} for f, info in intel["files"].items() for d in info["defs"] if d["name"] == symbol]
    refs = sorted(f for f, info in intel["files"].items() if symbol in info["names"] and not any(d["file"] == f for d in defs))
    return {"symbol": symbol, "definitions": defs, "referenced_in": refs}


def impact(intel, changed):
    """Files that (transitively) import the changed files, and the test files among them."""
    seen, todo = set(), [c.replace("\\", "/") for c in changed]
    while todo:
        f = todo.pop()
        for user in intel["rdeps"].get(f, []):
            if user not in seen:
                seen.add(user); todo.append(user)
    affected = sorted(seen - set(changed))
    return {"changed": changed, "affected": affected, "tests": [f for f in affected + list(changed) if TEST_FILE.search(f)]}


def endpoints(intel):
    return [{"file": f, **e} for f, info in sorted(intel["files"].items()) for e in info["endpoints"]]


def tests(intel):
    return [{"file": f, "count": len(info["tests"]), "tests": [t["name"] for t in info["tests"]]}
            for f, info in sorted(intel["files"].items()) if TEST_FILE.search(f) and info["tests"]]


def hotspots(repo, days=180, top=15):
    r = subprocess.run(["git", "log", f"--since={int(days)}.days", "--name-only", "--pretty=format:"], cwd=repo,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    c = Counter(l.strip() for l in r.stdout.splitlines() if l.strip())
    return [{"file": f, "commits": n} for f, n in c.most_common(top)]


def summary(intel):
    fs = intel["files"]
    return {"files": len(fs), "definitions": sum(len(f["defs"]) for f in fs.values()),
            "internal_imports": sum(len(d) for d in intel["deps"].values()), "endpoints": len(endpoints(intel)),
            "test_files": len(tests(intel)), "most_imported": sorted(((len(v), k) for k, v in intel["rdeps"].items()), reverse=True)[:8]}


def main():
    for st in (sys.stdout, sys.stderr):
        try: st.reconfigure(errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["summary", "find", "impact", "endpoints", "tests", "hotspots"])
    ap.add_argument("repo"); ap.add_argument("args", nargs="*"); ap.add_argument("--days", type=int, default=180)
    a = ap.parse_args()
    if a.cmd == "hotspots":
        out = hotspots(a.repo, a.days)
    else:
        intel = build(a.repo)
        out = {"summary": lambda: summary(intel), "find": lambda: find(intel, a.args[0]), "impact": lambda: impact(intel, a.args),
               "endpoints": lambda: endpoints(intel), "tests": lambda: tests(intel)}[a.cmd]()
    print(json.dumps(out, indent=1, default=sorted))


if __name__ == "__main__":
    main()
