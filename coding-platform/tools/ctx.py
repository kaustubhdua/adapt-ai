"""Token-free codebase awareness: symbol map + hybrid (BM25 + embeddings) code search.

  ctx.py index   <repo>                      build/refresh the index (incremental, by content hash)
  ctx.py search  <repo> "<query>" [-k 5] [--mode auto|hybrid|bm25|embed]
  ctx.py map     <repo>                      compact symbol map
  ctx.py context <repo> "<task>" [--budget 3000]   map head + best chunks, ready to prepend to a prompt
  ctx.py eval    <repo> [--queries file.json]      hit-rate of bm25 vs embeddings vs hybrid

Retrieval = BM25 over identifier-split tokens (camelCase / snake_case) fused with cosine similarity of
Ollama `nomic-embed-text` embeddings by reciprocal-rank fusion. Chunks are whole functions / classes /
markdown sections (not blind line windows). If Ollama is unreachable everything still works keyword-only
and says so. Everything runs locally; the index lives under <AI_HOME>\\index. Tokens are estimated as chars/4.
"""
import argparse
import ast
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter

from common import AI_HOME, load_config, ollama_url, http_json

# ---------------------------------------------------------------- ignore rules
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build",
             ".next", ".nuxt", ".idea", ".vscode", "target", ".pytest_cache", ".mypy_cache", ".ruff_cache",
             ".tox", "site-packages", ".gradle", "coverage", ".cache", "bower_components", "vendor"}
# Runtime folders under AI_HOME (models, caches, venvs, throwaway workspaces) are never source.
AI_HOME_KEEP = {"skills"}
SKIP_FILE_RE = re.compile(
    r"(^\.env|\.pem$|\.key$|\.crt$|\.p12$|\.pfx$|id_rsa|id_ed25519|secret|credential|^auth\.json$|token|"
    r"^\.npmrc$|^\.netrc$|\.lock$|package-lock\.json$|yarn\.lock$|pnpm-lock\.yaml$|poetry\.lock$|"
    r"\.min\.(js|css)$|\.map$)", re.I)
SECRET_CONTENT_RE = re.compile(
    r"(-----BEGIN [A-Z ]*PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|\bghp_[A-Za-z0-9]{30,}|\bsk-[A-Za-z0-9_-]{24,}|"
    r"\bxox[bp]-[A-Za-z0-9-]{10,}|\bAIza[0-9A-Za-z_-]{35}\b)")
CODE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".md", ".json", ".yaml", ".yml", ".toml",
             ".ps1", ".psm1", ".sh", ".bash", ".cmd", ".bat", ".html", ".css", ".scss", ".rs", ".go", ".java",
             ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".sql", ".txt", ".cfg", ".ini",
             ".vue", ".svelte", ".lua", ".r"}
NAMED_FILES = {"dockerfile", "makefile", "readme", "license"}
MAX_FILE_BYTES = 200_000          # size cap: bigger files are skipped
MAX_CHUNK_LINES, OVERLAP = 60, 6
CHUNK_CHARS = 1500                # stored / shown text per chunk
EMBED_CHARS = 1200                # text sent to the embedder per chunk
RRF_K = 60


def _glob_to_re(p):
    out, i = [], 0
    while i < len(p):
        c = p[i]
        if c == "*":
            if p.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
                continue
            if p.startswith("**", i):
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[" and p.find("]", i + 1) != -1:
            j = p.find("]", i + 1)
            body = p[i + 1:j]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append("[" + body.replace("\\", "\\\\") + "]")
            i = j
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


class IgnoreRules:
    """Small .gitignore engine: nested files, negation, dir-only, anchored, ** globs."""

    def __init__(self):
        self.rules = []  # (base, compiled regex, negate, dir_only)

    def add(self, base, lines):
        for raw in lines:
            line = raw.rstrip("\r\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            line = line.rstrip() if not line.endswith("\\ ") else line
            neg = line.startswith("!")
            if neg:
                line = line[1:]
            dir_only = line.endswith("/")
            line = line.rstrip("/")
            if not line:
                continue
            anchored = "/" in line
            line = line.lstrip("/")
            body = _glob_to_re(line)
            rx = re.compile(("" if anchored else "(?:.*/)?") + body + r"\Z")
            self.rules.append((base, rx, neg, dir_only))

    def ignored(self, rel, is_dir):
        res = False
        for base, rx, neg, dir_only in self.rules:
            if base:
                if not rel.startswith(base + "/"):
                    continue
                sub = rel[len(base) + 1:]
            else:
                sub = rel
            if dir_only and not is_dir:
                continue
            if rx.match(sub):
                res = not neg
        return res


def _is_env_dir(path):
    return os.path.exists(os.path.join(path, "pyvenv.cfg")) or os.path.exists(os.path.join(path, "python.exe"))


def iter_files(repo, use_gitignore=True):
    """Yield absolute paths of indexable files. Honors .gitignore/.ctxignore, skips deps, venvs, binaries,
    lockfiles, secret-looking files and anything over MAX_FILE_BYTES."""
    repo = os.path.abspath(repo)
    ai_home = os.path.abspath(AI_HOME)
    inside_ai_home = repo == ai_home or repo.startswith(ai_home + os.sep)
    rules = IgnoreRules()

    def walk(d, rel_d):
        for name in (".gitignore", ".ctxignore"):
            gi = os.path.join(d, name)
            if use_gitignore and os.path.isfile(gi):
                try:
                    with open(gi, encoding="utf-8", errors="replace") as f:
                        rules.add(rel_d, f.read().splitlines())
                except OSError:
                    pass
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            rel = (rel_d + "/" if rel_d else "") + e.name
            try:
                is_dir = e.is_dir(follow_symlinks=False)
                is_file = e.is_file(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                low = e.name.lower()
                if e.name in SKIP_DIRS or low.startswith("venv") or low.startswith(".venv"):
                    continue
                if not inside_ai_home and os.path.dirname(e.path) == ai_home and e.name not in AI_HOME_KEEP:
                    continue
                if rules.ignored(rel, True) or _is_env_dir(e.path):
                    continue
                yield from walk(e.path, rel)
            elif is_file:
                if SKIP_FILE_RE.search(e.name) or rules.ignored(rel, False):
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                if ext not in CODE_EXTS and e.name.lower() not in NAMED_FILES:
                    continue
                try:
                    if e.stat().st_size > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                yield e.path

    yield from walk(repo, "")


def read_text(p):
    try:
        with open(p, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    if b"\x00" in raw[:4096]:
        return None
    text = raw.decode("utf-8", "replace")
    if SECRET_CONTENT_RE.search(text):
        return None
    return text


# ---------------------------------------------------------------- chunking
_DEF_RX = re.compile(
    r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:pub(?:\([a-z]+\))?\s+)?"
    r"(?:function\*?|class|def|fn|func|interface|struct|enum|trait|impl|type|const|let|var|public|private|"
    r"static|protected)\s+(?:static\s+|async\s+|final\s+)*([A-Za-z_$][\w$-]*)")
_PS_CASE_RX = re.compile(r"^\s{0,4}'([\w-]+)'\s*\{")
_MD_HEAD_RX = re.compile(r"^(#{1,4})\s+(.+?)\s*$")


def _windows(s, e, sym):
    if e - s + 1 <= MAX_CHUNK_LINES:
        return [(s, e, sym)]
    out = []
    step = MAX_CHUNK_LINES - OVERLAP
    while s <= e:
        out.append((s, min(e, s + MAX_CHUNK_LINES - 1), sym))
        if s + MAX_CHUNK_LINES - 1 >= e:
            break
        s += step
    return out


def _fill_gaps(spans, n, sym="<top>"):
    """Cover lines not inside any span so no text is lost."""
    spans = sorted(spans)
    out, cur = [], 1
    for s, e, name in spans:
        if s > cur:
            out.append((cur, s - 1, sym))
        out.append((s, e, name))
        cur = max(cur, e + 1)
    if cur <= n:
        out.append((cur, n, sym))
    return out


def _py_spans(text):
    tree = ast.parse(text)
    fn = (ast.FunctionDef, ast.AsyncFunctionDef)

    def start(n):
        return min([n.lineno] + [d.lineno for d in n.decorator_list])

    spans = []
    for n in tree.body:
        if isinstance(n, fn):
            spans.append((start(n), n.end_lineno, n.name))
        elif isinstance(n, ast.ClassDef):
            s, e = start(n), n.end_lineno
            methods = [m for m in n.body if isinstance(m, fn)]
            if e - s + 1 > MAX_CHUNK_LINES and methods:
                spans.append((s, start(methods[0]) - 1, n.name))
                for m in methods:
                    spans.append((start(m), m.end_lineno, f"{n.name}.{m.name}"))
            else:
                spans.append((s, e, n.name))
    return spans


def _regex_spans(lines, ext):
    marks = []
    for i, ln in enumerate(lines):
        if ext == ".md":
            m = _MD_HEAD_RX.match(ln)
            if m:
                marks.append((i + 1, m.group(2)))
            continue
        if ln[:1] in (" ", "\t") and not (ext == ".ps1" and _PS_CASE_RX.match(ln)):
            if not (ext in (".js", ".ts", ".jsx", ".tsx", ".java", ".cs", ".kt") and len(ln) - len(ln.lstrip()) <= 2):
                continue
        m = _DEF_RX.match(ln.lstrip())
        if m:
            marks.append((i + 1, m.group(1)))
            continue
        if ext == ".ps1":
            m = _PS_CASE_RX.match(ln)
            if m:
                marks.append((i + 1, "cmd " + m.group(1)))
    spans = []
    for j, (ln, name) in enumerate(marks):
        end = marks[j + 1][0] - 1 if j + 1 < len(marks) else len(lines)
        spans.append((ln, end, name))
    return spans


def chunk_file(rel, text):
    """Split a file into chunks along function/class (or markdown heading) boundaries.
    Returns [{start, end, sym, text}]."""
    lines = text.splitlines()
    if not lines:
        return []
    ext = os.path.splitext(rel)[1].lower()
    spans = None
    if ext == ".py":
        try:
            spans = _py_spans(text)
        except (SyntaxError, ValueError):
            spans = None
    elif ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".ps1", ".psm1", ".md", ".rs", ".go", ".java",
                 ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".sh", ".lua"):
        spans = _regex_spans(lines, ext)
    if not spans:
        spans = [(1, len(lines), os.path.basename(rel))]
    out = []
    for s, e, sym in _fill_gaps(spans, len(lines), os.path.basename(rel) if ext == ".md" else "<top>"):
        for ws, we, wsym in _windows(s, e, sym):
            body = "\n".join(lines[ws - 1:we])
            if len(body.strip()) < 15:
                continue
            out.append({"start": ws, "end": we, "sym": wsym, "text": body[:CHUNK_CHARS]})
    return out


# ---------------------------------------------------------------- tokens / BM25
STOP = set("a an the of to in on for and or is are was be it this that these those with as at by from how does do "
           "what where which when why who whom can i we you they our your its into than then so not no if but "
           "should would could will use used using get gets set code file files function functions".split())
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*|\d+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _stem(w):
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    elif len(w) > 4 and w.endswith("es") and not w.endswith("ses"):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return w


def tokens(text, stop=False):
    """Identifier-aware tokens: snake_case and camelCase are split, the whole identifier is kept too."""
    out = []
    for raw in _WORD.findall(text):
        parts = [p for seg in raw.split("_") for p in _CAMEL.split(seg) if p]
        low = [p.lower() for p in parts]
        if len(low) > 1:
            out.append(raw.lower().replace("_", ""))
        out.extend(low)
    res = []
    for t in out:
        if len(t) < 2 or (stop and t in STOP):
            continue
        res.append(_stem(t))
    return res


def chunk_doc_tokens(rel, chunk):
    """Tokens of a chunk with the symbol name (x3) and file path (x2) boosted."""
    return tokens(chunk["text"]) + tokens(chunk["sym"]) * 3 + tokens(rel) * 2


class Index:
    """Loaded index: chunk list, lazily built BM25 stats and unit-length vectors."""

    def __init__(self, data):
        self.data = data
        self.chunks = []   # (rel, chunk)
        for rel, fd in data["files"].items():
            for c in fd["chunks"]:
                self.chunks.append((rel, c))
        self._tf = None
        self._df = None
        self._len = None
        self._vecs = None

    @property
    def has_vectors(self):
        return any(c.get("vec") for _, c in self.chunks)

    def _build_bm25(self):
        self._tf, self._len, self._df = [], [], Counter()
        for rel, c in self.chunks:
            tf = Counter(chunk_doc_tokens(rel, c))
            self._tf.append(tf)
            self._len.append(sum(tf.values()))
            self._df.update(tf.keys())
        self._avg = (sum(self._len) / len(self._len)) if self._len else 1.0

    def bm25(self, query, k1=1.2, b=0.75):
        """-> list of (score, chunk_idx) best first (score > 0)."""
        if self._tf is None:
            self._build_bm25()
        q = [t for t in dict.fromkeys(tokens(query, stop=True))]
        n = len(self.chunks)
        out = []
        for i, tf in enumerate(self._tf):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if not f:
                    continue
                idf = math.log(1 + (n - self._df[t] + 0.5) / (self._df[t] + 0.5))
                s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * self._len[i] / self._avg))
            if s > 0:
                out.append((s, i))
        out.sort(key=lambda t: -t[0])
        return out

    def _unit_vecs(self):
        if self._vecs is None:
            self._vecs = []
            for _, c in self.chunks:
                v = c.get("vec")
                if v:
                    nrm = math.sqrt(sum(x * x for x in v)) or 1.0
                    self._vecs.append([x / nrm for x in v])
                else:
                    self._vecs.append(None)
        return self._vecs

    def dense(self, qvec):
        nq = math.sqrt(sum(x * x for x in qvec)) or 1.0
        q = [x / nq for x in qvec]
        out = []
        for i, v in enumerate(self._unit_vecs()):
            if v is not None:
                out.append((sum(a * b for a, b in zip(q, v)), i))
        out.sort(key=lambda t: -t[0])
        return out


def rrf(rank_lists, k=RRF_K):
    """Reciprocal-rank fusion. rank_lists: lists of ids best-first. -> [(id, score)] best first."""
    score = {}
    for lst in rank_lists:
        for r, i in enumerate(lst):
            score[i] = score.get(i, 0.0) + 1.0 / (k + r + 1)
    return sorted(score.items(), key=lambda t: -t[1])


# ---------------------------------------------------------------- embeddings
def ollama_up(cfg=None, timeout=3):
    try:
        http_json(ollama_url(cfg) + "/api/version", timeout=timeout)
        return True
    except Exception:
        return False


def embed(texts, cfg, prefix):
    model = cfg["roles"]["embed"]
    out = []
    for i in range(0, len(texts), 16):
        batch = [prefix + t[:EMBED_CHARS] for t in texts[i:i + 16]]
        r = http_json(ollama_url(cfg) + "/api/embed", {"model": model, "input": batch}, timeout=600)
        out += r["embeddings"]
    return out


def make_embedder(cfg=None):
    """-> embedder(texts, prefix) using Ollama, or None when Ollama is unreachable."""
    cfg = cfg or load_config()
    if not ollama_up(cfg):
        return None
    return lambda texts, prefix: embed(texts, cfg, prefix)


def embed_text(rel, c):
    return f"{rel}\n{c['sym']}\n{c['text']}"[:EMBED_CHARS]


# ---------------------------------------------------------------- index build
def index_path(repo):
    h = hashlib.sha1(os.path.abspath(repo).lower().encode()).hexdigest()[:12]
    d = os.path.join(AI_HOME, "index")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, h + ".json")


def _save(ip, data):
    tmp = ip + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(tmp, ip)


def load_index(repo):
    ip = index_path(repo)
    if not os.path.exists(ip):
        return None
    with open(ip, encoding="utf-8") as f:
        return Index(json.load(f))


def build_index(repo, cfg=None, verbose=True, embedder="auto", max_embed=None):
    """Incremental: unchanged files (same content hash) are reused, changed files are re-chunked and only
    chunks whose text changed are re-embedded. embedder: callable(texts, prefix)->vectors, None (keyword
    only) or "auto" (Ollama if reachable). max_embed caps how many chunks are embedded this run.
    Returns stats dict."""
    cfg = cfg or load_config()
    repo = os.path.abspath(repo)
    model = cfg["roles"]["embed"]
    if embedder == "auto":
        embedder = make_embedder(cfg)
    ip = index_path(repo)
    old_files, old_vec = {}, {}
    if os.path.exists(ip):
        try:
            with open(ip, encoding="utf-8") as f:
                od = json.load(f)
            if od.get("model") == model:
                old_files = od.get("files", {})
                for rel, fd in old_files.items():
                    for c in fd["chunks"]:
                        if c.get("vec"):
                            old_vec[hashlib.sha1(embed_text(rel, c).encode()).hexdigest()] = c["vec"]
        except (OSError, ValueError, KeyError):
            old_files = {}
    files, st = {}, Counter()
    pending = []  # (rel, chunk)
    for p in iter_files(repo):
        rel = os.path.relpath(p, repo).replace("\\", "/")
        try:
            s = os.stat(p)
        except OSError:
            continue
        sig = f"{s.st_size}:{int(s.st_mtime)}"
        o = old_files.get(rel)
        if o and o.get("sig") == sig:
            files[rel] = o
            st["reused"] += 1
            continue
        text = read_text(p)
        if not text or not text.strip():
            continue
        h = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
        if o and o.get("hash") == h:
            o["sig"] = sig
            files[rel] = o
            st["reused"] += 1
            continue
        cs = chunk_file(rel, text)
        for c in cs:
            v = old_vec.get(hashlib.sha1(embed_text(rel, c).encode()).hexdigest())
            if v:
                c["vec"] = v
        files[rel] = {"sig": sig, "hash": h, "chunks": cs}
        st["changed"] += 1
    for rel, fd in files.items():
        for c in fd["chunks"]:
            if not c.get("vec"):
                pending.append((rel, c))
    data = {"repo": repo, "built": time.time(), "model": model, "files": files}
    embedded, failed = 0, 0
    if embedder and pending:
        todo = pending if max_embed is None else pending[:max_embed]
        last_save = time.time()
        for i in range(0, len(todo), 16):
            batch = todo[i:i + 16]
            try:
                vecs = embedder([embed_text(r, c) for r, c in batch], "search_document: ")
            except Exception as ex:  # Ollama died mid-way: keep what we have
                failed = len(todo) - i
                if verbose:
                    print(f"index: embedding stopped ({ex}); {failed} chunks left keyword-only")
                break
            for (r, c), v in zip(batch, vecs):
                c["vec"] = [round(x, 5) for x in v]
            embedded += len(batch)
            if verbose and (i // 16) % 10 == 0:
                print(f"index: embedded {embedded}/{len(todo)}", flush=True)
            if time.time() - last_save > 60:       # checkpoint so a long run is resumable
                _save(ip, data)
                last_save = time.time()
    _save(ip, data)
    n_chunks = sum(len(fd["chunks"]) for fd in files.values())
    no_vec = sum(1 for fd in files.values() for c in fd["chunks"] if not c.get("vec"))
    stats = {"files": len(files), "chunks": n_chunks, "files_changed": st["changed"], "files_reused": st["reused"],
             "chunks_embedded": embedded, "chunks_without_vector": no_vec, "path": ip,
             "embedder": "ollama" if embedder else "none (keyword-only)"}
    if verbose:
        print(f"index: {len(files)} files, {n_chunks} chunks ({st['changed']} files re-chunked, "
              f"{st['reused']} reused, {embedded} chunks embedded, {no_vec} without vector) -> {ip}")
    return stats


# ---------------------------------------------------------------- retrieval
def retrieve(idx, query, mode="auto", cfg=None, qvec=None, exclude=(), limit=60):
    """-> {"mode": used mode, "note": str, "hits": [(chunk_idx, score)] best first}.
    mode: auto (hybrid if vectors + Ollama available, else bm25), hybrid, bm25, embed."""
    cfg = cfg or load_config()
    note = ""
    skip = set(exclude)
    ok = lambda i: idx.chunks[i][0] not in skip  # noqa: E731
    bm = [i for _, i in idx.bm25(query) if ok(i)][:limit]
    use = mode
    em = []
    if mode in ("auto", "hybrid", "embed"):
        if not idx.has_vectors:
            note = "index has no embeddings - keyword-only (run `index` with Ollama up)"
            use = "bm25"
        else:
            try:
                if qvec is None:
                    qvec = embed([query], cfg, "search_query: ")[0]
                em = [i for _, i in idx.dense(qvec) if ok(i)][:limit]
                use = "embed" if mode == "embed" else "hybrid"
            except Exception as ex:
                note = f"Ollama unreachable ({type(ex).__name__}) - keyword-only (BM25) retrieval"
                use = "bm25"
    if use == "bm25":
        hits = [(i, 1.0 / (RRF_K + r + 1)) for r, i in enumerate(bm)]
    elif use == "embed":
        hits = [(i, 1.0 / (RRF_K + r + 1)) for r, i in enumerate(em)]
    else:
        hits = _fuse_by_file(idx, bm, em)
    return {"mode": use, "note": note, "hits": hits}


def _fuse_by_file(idx, bm, em):
    """RRF at FILE level (a file's rank in each list = its best chunk), then chunks inside the winning files
    ordered by chunk-level RRF. Fusing whole files measured better than fusing raw chunks (see docs)."""
    def file_order(lst):
        seen = []
        for i in lst:
            rel = idx.chunks[i][0]
            if rel not in seen:
                seen.append(rel)
        return seen
    frank = {rel: n for n, (rel, _) in enumerate(rrf([file_order(bm), file_order(em)]))}
    chunk_score = dict(rrf([bm, em]))
    ids = sorted(chunk_score, key=lambda i: (frank[idx.chunks[i][0]], -chunk_score[i]))
    return [(i, chunk_score[i]) for i in ids]


def files_from_hits(idx, hits, k=5):
    """Collapse chunk hits to files (best chunk each). -> [(rel, chunk_idx, score)]."""
    seen, out = set(), []
    for i, s in hits:
        rel = idx.chunks[i][0]
        if rel in seen:
            continue
        seen.add(rel)
        out.append((rel, i, s))
        if len(out) >= k:
            break
    return out


def ensure_index(repo, cfg=None, max_embed=48):
    """Refresh the index cheaply before a query: new/changed files are chunked always (keyword search is
    instantly fresh); at most max_embed chunks are embedded inline, the rest wait for `index`."""
    stats = build_index(repo, cfg, verbose=False, embedder="auto", max_embed=max_embed)
    return load_index(repo), stats


def search(repo, query, k=5, cfg=None, mode="auto", refresh=True):
    """Backwards-compatible: plain list of {file, score, line, snippet, ...}."""
    return search_ex(repo, query, k, cfg, mode, refresh)[0]


def search_ex(repo, query, k=5, cfg=None, mode="auto", refresh=True):
    """-> (results, note); note says when retrieval fell back to keyword-only."""
    cfg = cfg or load_config()
    if refresh or load_index(repo) is None:
        idx, _ = ensure_index(repo, cfg)
    else:
        idx = load_index(repo)
    r = retrieve(idx, query, mode, cfg)
    res = []
    for rel, i, s in files_from_hits(idx, r["hits"], k):
        c = idx.chunks[i][1]
        res.append({"file": rel, "score": round(s, 5), "line": c["start"], "end": c["end"], "symbol": c["sym"],
                    "snippet": c["text"][:600], "mode": r["mode"]})
    return res, r["note"]


# ---------------------------------------------------------------- symbol map
def symbol_entries(repo):
    out = []
    for p in sorted(iter_files(repo)):
        rel = os.path.relpath(p, repo).replace("\\", "/")
        text = read_text(p)
        if not text:
            continue
        syms = []
        if p.endswith(".py"):
            try:
                for n in ast.parse(text).body:
                    if isinstance(n, ast.ClassDef):
                        ms = [m.name for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
                        syms.append(f"class {n.name}({', '.join(ms[:8])})")
                    elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        syms.append(f"def {n.name}(...)")
            except SyntaxError:
                pass
        elif p.endswith(".md"):
            syms = [m.group(2) for m in (_MD_HEAD_RX.match(ln) for ln in text.splitlines()) if m and len(m.group(1)) <= 2][:6]
        else:
            rx = r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|const|interface|type|def|fn|func)\s+([A-Za-z_][\w]*)"
            syms = [m.group(1) for m in re.finditer(rx, text, re.M)][:12]
        if syms:
            out.append((rel, f"{rel}: " + "; ".join(syms[:12])))
    return out


def symbol_map(repo, max_lines=200):
    return "\n".join(line for _, line in symbol_entries(repo)[:max_lines])


# ---------------------------------------------------------------- context
def est_tokens(s):
    return (len(s) + 3) // 4


def build_context(repo, task, budget=3000, cfg=None, mode="auto", refresh=True):
    """Repo-map head + best chunks within `budget` tokens (chars/4). Returns (text, info)."""
    cfg = cfg or load_config()
    idx = None
    if refresh or load_index(repo) is None:
        idx, _ = ensure_index(repo, cfg)
    else:
        idx = load_index(repo)
    r = retrieve(idx, task, mode, cfg)
    notice = ""
    if r["mode"] == "bm25" and mode != "bm25":
        notice = "NOTE: " + (r["note"] or "keyword-only (BM25) retrieval") + "; semantic matching is off.\n"
    elif r["mode"] == "bm25":
        notice = "NOTE: keyword-only (BM25) retrieval requested.\n"
    head = f"# Codebase context for: {task.strip()[:200]}\n{notice}"
    used = est_tokens(head)
    # --- chunks first decide which files are relevant, map head is built relevance-first
    picked, per_file = [], Counter()
    for i, _s in r["hits"]:
        rel = idx.chunks[i][0]
        if per_file[rel] >= 3:
            continue
        picked.append(i)
        per_file[rel] += 1
        if len(picked) >= 40:
            break
    map_budget = max(120, int(budget * 0.25))
    ents = symbol_entries(repo)
    rel_first = [rel for rel in dict.fromkeys(idx.chunks[i][0] for i in picked)]
    order = {rel: n for n, rel in enumerate(rel_first)}
    ents.sort(key=lambda e: (order.get(e[0], len(order)), e[0]))
    map_lines, mused = [], est_tokens("## Repo map\n")
    for _rel, line in ents:
        t = est_tokens(line + "\n")
        if mused + t > map_budget:
            break
        map_lines.append(line[:240])
        mused += t
    out = [head, "## Repo map (relevant files first)\n" + "\n".join(map_lines) + "\n"]
    used += mused
    out.append("## Relevant code\n")
    used += est_tokens(out[-1])
    included = []
    for i in picked:
        rel, c = idx.chunks[i]
        hdr = f"### {rel}:{c['start']}-{c['end']} ({c['sym']})\n"
        body = c["text"]
        t = est_tokens(hdr + body + "\n```\n```\n")
        if used + t > budget:
            room = (budget - used) * 4 - len(hdr) - 12
            if room < 400:
                continue
            body = body[:room].rsplit("\n", 1)[0] + "\n... [truncated]"
            t = est_tokens(hdr + body + "\n```\n```\n")
            if used + t > budget:
                continue
        out.append(f"{hdr}```\n{body}\n```\n")
        used += t
        included.append(f"{rel}:{c['start']}")
    text = "\n".join(out)
    info = {"mode": r["mode"], "note": r["note"], "tokens": est_tokens(text), "budget": budget,
            "chunks": len(included), "refs": included}
    return text, info


# ---------------------------------------------------------------- evaluation
EVAL_EXCLUDE = ("tools/ctx.py", "tools/tests/test_ctx.py", "docs/CODE-SEARCH.md")  # contain the queries themselves

# Labelled queries for the D:\kd ai repo: (natural-language query, file that should be found).
# Written before looking at any retrieval result. Mix of behaviour descriptions and identifier lookups.
KD_AI_EVAL = [
    ("which local model should handle an easy versus a hard coding task", "tools/router.py"),
    ("rotate between free hosted providers when one hits a rate limit", "tools/gateway.py"),
    ("run a queue of tasks until a time or task limit is reached", "tools/work.py"),
    ("list installed coding agents and run one in a throwaway git worktree", "tools/agents.py"),
    ("load markdown skill files and turn one into a prompt", "tools/skills.py"),
    ("HTTP server that powers the web UI and exposes /api/status", "tools/server.py"),
    ("agent loop that edits a repo then runs tests and retries on failure", "tools/agent.py"),
    ("helper to POST json to Ollama without using any proxy", "tools/common.py"),
    ("distill training examples from a stronger teacher model", "train/distill.py"),
    ("build a fine-tuning dataset from collected prompts", "train/mkdata.py"),
    ("how the 18 task benchmark scores a model", "eval/run_eval.py"),
    ("measure tokens per second and memory use of a model", "eval/bench.py"),
    ("score a hosted model through the gateway on the same tasks", "eval/run_eval_gateway.py"),
    ("start ollama and the ui and record process ids so stop only kills our own", "scripts/start.ps1"),
    ("check that python, ollama and models are installed correctly", "scripts/doctor.ps1"),
    ("which providers are configured and what are their base urls and free limits", "config/providers.json"),
    ("which model is used for embeddings versus chat roles", "config/models.json"),
    ("why we chose these local models and what was rejected", "docs/DECISIONS.md"),
    ("tests for provider fallback ordering", "tools/tests/test_gateway.py"),
    ("unit test for choosing the cloud tier when allowed by env var", "tools/tests/test_router.py"),
]


def _file_rank(idx, hits, target):
    seen = []
    for i, _ in hits:
        rel = idx.chunks[i][0]
        if rel not in seen:
            seen.append(rel)
        if rel == target:
            return len(seen)
    return None


def run_eval(repo, queries=None, cfg=None, exclude=EVAL_EXCLUDE, refresh=True, k=5):
    cfg = cfg or load_config()
    queries = queries or KD_AI_EVAL
    if refresh:
        idx, _ = ensure_index(repo, cfg, max_embed=None)
    else:
        idx = load_index(repo)
    have_vec = idx.has_vectors and ollama_up(cfg)
    modes = ["bm25"] + (["embed", "hybrid"] if have_vec else [])
    ranks = {m: [] for m in modes}
    rows = []
    for q, target in queries:
        qvec = embed([q], cfg, "search_query: ")[0] if have_vec else None
        row = {"query": q, "target": target}
        for m in modes:
            r = retrieve(idx, q, m, cfg, qvec=qvec, exclude=exclude)
            rk = _file_rank(idx, r["hits"], target)
            ranks[m].append(rk)
            row[m] = rk
        rows.append(row)
    n = len(queries)
    summary = {}
    for m in modes:
        rs = ranks[m]
        summary[m] = {"top1": sum(1 for r in rs if r == 1) / n, "top5": sum(1 for r in rs if r and r <= 5) / n,
                      "mrr": sum(1.0 / r for r in rs if r) / n}
    # token economics: retrieved context vs pasting every indexed file
    repo = os.path.abspath(repo)
    whole = sum(len(read_text(os.path.join(repo, rel)) or "") for rel in idx.data["files"])
    toks = []
    for q, _t in queries:
        text, _info = build_context(repo, q, budget=3000, cfg=cfg, refresh=False)
        toks.append(est_tokens(text))
    tokens = {"repo_files": len(idx.data["files"]), "whole_repo_tokens": est_tokens("x" * whole),
              "context_tokens_avg": sum(toks) // max(len(toks), 1), "context_tokens_max": max(toks),
              "estimator": "chars/4"}
    return {"queries": n, "modes": modes, "summary": summary, "rows": rows, "tokens": tokens,
            "excluded_from_ranking": list(exclude), "chunks": len(idx.chunks)}


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(prog="ctx.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("index")
    p.add_argument("repo")
    p.add_argument("--no-embed", action="store_true", help="keyword index only")
    p = sub.add_parser("search")
    p.add_argument("repo")
    p.add_argument("query", nargs="+")
    p.add_argument("-k", type=int, default=5)
    p.add_argument("--mode", default="auto", choices=["auto", "hybrid", "bm25", "embed"])
    p = sub.add_parser("map")
    p.add_argument("repo")
    p = sub.add_parser("context")
    p.add_argument("repo")
    p.add_argument("task", nargs="+")
    p.add_argument("--budget", type=int, default=3000)
    p.add_argument("--mode", default="auto", choices=["auto", "hybrid", "bm25", "embed"])
    p = sub.add_parser("eval")
    p.add_argument("repo")
    p.add_argument("--queries", help="json file: [[query, expected_file], ...]")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "index":
        build_index(a.repo, embedder=None if a.no_embed else "auto")
    elif a.cmd == "search":
        res, note = search_ex(a.repo, " ".join(a.query), k=a.k, mode=a.mode)
        if note:
            print("# " + note, file=sys.stderr)
        print(json.dumps(res, indent=2))
    elif a.cmd == "map":
        print(symbol_map(a.repo))
    elif a.cmd == "context":
        text, info = build_context(a.repo, " ".join(a.task), a.budget, mode=a.mode)
        print(text)
        print(f"# ctx: mode={info['mode']} ~{info['tokens']} tokens of budget {info['budget']} (chars/4), "
              f"{info['chunks']} chunks", file=sys.stderr)
    elif a.cmd == "eval":
        qs = None
        if a.queries:
            with open(a.queries, encoding="utf-8") as f:
                qs = [tuple(x) for x in json.load(f)]
        res = run_eval(a.repo, qs)
        print(json.dumps(res, indent=2) if a.json else format_eval(res))
    return 0


def format_eval(res):
    lines = [f"queries={res['queries']} chunks={res['chunks']} (ranking excludes {', '.join(res['excluded_from_ranking'])})",
             f"{'mode':8} {'top1':>6} {'top5':>6} {'MRR':>6}"]
    for m in res["modes"]:
        s = res["summary"][m]
        lines.append(f"{m:8} {s['top1']:6.0%} {s['top5']:6.0%} {s['mrr']:6.3f}")
    lines.append("")
    lines.append("per query (file rank, - = not found):")
    for r in res["rows"]:
        lines.append("  " + " ".join(f"{m}={r[m] or '-'}" for m in res["modes"]) + f"  {r['target']}  <- {r['query']}")
    t = res["tokens"]
    lines.append("")
    lines.append(f"tokens ({t['estimator']}): whole repo {t['whole_repo_tokens']} over {t['repo_files']} files; "
                 f"context(budget 3000) avg {t['context_tokens_avg']}, max {t['context_tokens_max']}")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
