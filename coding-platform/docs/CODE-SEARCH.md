# Code search (token-free codebase awareness)

`tools/ctx.py` finds the right code in a repo locally, spending zero model tokens.

```powershell
scripts\ai.ps1 index   <repo>                 # build / refresh (incremental by content hash)
scripts\ai.ps1 search  <repo> "query"         # top files + best chunk (JSON)
scripts\ai.ps1 map     <repo>                 # symbol map
scripts\ai.ps1 context <repo> "task text" -Budget 3000   # repo-map head + best chunks, ready to prepend to a prompt
python tools\ctx.py eval <repo> [--queries file.json]    # hit rates: bm25 vs embeddings vs hybrid
```

## How it works

* **Files**: walks the repo honoring `.gitignore` (nested, negation, `**`) and `.ctxignore`; skips `node_modules`,
  venvs (any dir named `venv*`/`.venv*`, or containing `pyvenv.cfg`/`python.exe`), `site-packages`, build output,
  binaries (only known text/code extensions are read), lockfiles, secret-looking names (`.env*`, `*.pem`, `*.key`,
  `credential*`, `secret*`, `auth.json`, `*token*`, `.npmrc`...), files whose *content* looks like a key
  (`sk-...`, `AKIA...`, `ghp_...`, private-key blocks), and files over 200 KB. Under `AI_HOME` the runtime folders
  (models, caches, venvs, workspaces) are skipped unless you index `AI_HOME` itself. The old walker returned 83,423
  files for `D:\kd ai` (it walked `venv-jarvis`, the embedded Python, caches); the new one returns 74.
* **Chunks**: one chunk per function / class (Python via `ast`, methods split out of big classes, decorators kept),
  per markdown heading, per `function/class/def/fn/...` block in JS/TS/PowerShell/Rust/Go/etc.; long ones are
  windowed (60 lines, 6 overlap). Uncovered lines become `<top>` chunks, so nothing is lost.
* **Keyword (BM25)**: tokens split `snake_case` and `camelCase` (the whole identifier is kept too), light
  stemming, stopwords dropped from queries; symbol name counted x3 and file path x2.
* **Embeddings**: Ollama `nomic-embed-text` (768-d), input = `path + symbol + code`. Query/document prefixes are
  the model's `search_query:` / `search_document:`. Confirmed in this repo: `config/models.json` role `embed` =
  `nomic-embed-text`, served by Ollama at 127.0.0.1:11434; index was built through it (vectors are 768 floats).
* **Hybrid**: reciprocal-rank fusion (k=60) of the BM25 and embedding rankings, done **per file** (each file's
  rank in a list is its best chunk); chunks inside winning files are ordered by chunk-level RRF.
* **Incremental**: per file `size:mtime` fast path, then SHA-1 of content; for a changed file only chunks whose
  text changed are re-embedded. Deleted files are dropped; changing the embed model invalidates vectors. A
  killed or failed embedding run keeps its checkpoint and resumes on the next `index`.
* **Index** lives at `<AI_HOME>\index\<hash>.json` (keyword part is always written; vectors fill in when Ollama is up).
  `search`/`context` refresh the keyword side instantly and embed at most 48 new chunks inline; run `index` for more.

## Ollama down

`search`/`context` fall back to keyword-only (BM25) and say so: `context` prints
`NOTE: Ollama unreachable (...) - keyword-only (BM25) retrieval; semantic matching is off.` right under its header;
`search` prints the note to stderr. `index --no-embed` builds a keyword-only index without touching Ollama.

## Measured results

Method: 20 labelled queries for `D:\kd ai` (list in `KD_AI_EVAL` in `tools/ctx.py`), each with the one file that
should be found; queries were written before running retrieval, labels checked against the files' own docstrings.
A hit means that file appears at file-rank 1 (top-1) or within the first 5 distinct files (top-5). The three files
that contain the queries themselves (`tools/ctx.py`, `tools/tests/test_ctx.py`, this doc) are excluded from
ranking. Index: 74 files, 659 chunks (699 after adding these files). Not a speed benchmark; CPU was shared.

`D:\kd ai`, 20 queries:

| mode | top-1 | top-5 | MRR |
|---|---|---|---|
| keyword (BM25) only | 30% (6/20) | 80% (16/20) | 0.500 |
| embeddings only | 40% (8/20) | 80% (16/20) | 0.527 |
| **hybrid (file-level RRF)** | **45% (9/20)** | **80% (16/20)** | **0.606** |

Honest caveats:
* 20 queries is a small sample; one query is 5 points. Top-5 is identical for all three modes.
* My first hybrid fused raw chunks and scored *worse* than either alone (top-1 25%, MRR 0.503). I then switched to
  file-level fusion after seeing those numbers, on the same 20 queries, so the 45% is slightly optimistic. Chunk-sum
  fusion was also tried (top-1 25%, top-5 65%) and rejected.
* Hard misses (all modes weak): `train/mkdata.py` for "build a fine-tuning dataset" (hybrid rank 24),
  `eval/run_eval.py` for "how the 18 task benchmark scores a model" (17), `scripts/doctor.ps1` for an install
  health check (embeddings did not find it in the top 60 chunks; hybrid 27). "Not found" = outside the 60-chunk pool.

A second, larger repo, aider's installed source (`ai\venv\Lib\site-packages\aider`, 171 files, 2010 chunks), 9
labelled queries (labels from knowing the project):

| mode | top-1 | top-5 | MRR |
|---|---|---|---|
| keyword | 44% (4/9) | 89% (8/9) | 0.602 |
| embeddings | 44% (4/9) | 89% (8/9) | 0.600 |
| hybrid | 44% (4/9) | 89% (8/9) | 0.662 |

Too few queries to separate the modes on top-1; hybrid only wins on MRR.

### Tokens: retrieved context vs pasting the repo

Estimator: characters / 4 (rough; not a real tokenizer).

| repo | all indexed files pasted | `context --budget 3000` (avg / max over the eval queries) |
|---|---|---|
| `D:\kd ai` (76 files) | ~158,000 tokens | 2,820 / 2,977 |
| aider (171 files) | ~284,000 tokens | 2,891 / 2,939 |

That is about 1.8% and 1.0% of pasting everything, at the budget of 3000. It is a budget, so the saving is by
construction; what the eval measures is whether the right file is in it (top-5 hit rate above is the closest proxy).

## `context` command

`python tools/ctx.py context <repo> "task text" --budget 3000` prints (stdout) a header, a **repo map** (about
25% of the budget, files relevant to the task first) and **relevant code** chunks (whole chunks, at most 3 per file,
the last one truncated if it nearly fits), never exceeding the budget by the chars/4 estimate. A one-line summary
(mode, tokens, chunk count) goes to stderr. `search()` still returns a plain list of dicts (`file`, `score`,
`line`, `snippet`, plus `end`, `symbol`, `mode`); `search_ex()` returns `(list, note)`.

## Tests

`python -m unittest discover -s tools\tests` (109 tests in total at time of writing, 32 of them in `test_ctx.py`, which needs no Ollama, it uses a fake
hashing embedder) covers tokenizing, chunking, ignore rules, size cap, secret skipping, incremental re-index
(no re-embedding when nothing changed, one chunk when one function changed), RRF, fallback, budget, and the
Ollama-down CLI path.
