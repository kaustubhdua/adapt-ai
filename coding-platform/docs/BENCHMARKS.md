# BENCHMARKS (measured on this machine)

Machine: Windows 11 laptop, Ryzen 7 5700U (8 cores / 16 threads), 15 GB RAM, **CPU only** (Ollama `size_vram: 0`),
Ollama 0.40.16, models `qwen2.5-coder:1.5b` and `:7b` (Q4_K_M, 7B reports 7.6B parameters).
Generated with `eval/report.py` from `eval/results/*.json`. How the tasks work and what their checks can and
cannot show is in [EVAL.md](EVAL.md); read that first.

**All numbers are noisy.** Other applications were running the whole time and free RAM was low (see tables).
Speed in particular changed by 2x between runs of the same model (below). Treat tok/s as "order of magnitude on
a busy laptop", not as a spec. Every task result is a single run (temperature 0, seed 7), no confidence interval.

## 1. Task results (18 private tasks, 2026-12-15)

| Model | Repair attempts | Pass first try | Pass final | write /7 | fix /5 | refactor /3 | explain /3 | Median decode tok/s | Avg s/task | Model RAM MB |
|---|---|---|---|---|---|---|---|---|---|---|
| qwen2.5-coder:1.5b | 0 | 7/18 | 7/18 | 2 | 2 | 1 | 2 | 11.47 | 13.0 | 1068 |
| qwen2.5-coder:7b | 0 (e03 re-run, see note) | 14/18 | 14/18 | 6 | 3 | 3 | 2 | 2.89 (not clean) | 83.3 (not clean) | 4835 |
| qwen2.5-coder:7b | 2 | 14/18 | 14/18 | 6 | 3 | 3 | 2 | 4.53 | 44.6 | 4732 |

Per-category counts are final passes. Free RAM was **not recorded** for the first three runs (`run_eval.py` now records it per run and per task; the only
recorded value so far is the e03 re-run above). `bench.py` runs record it (section 2).

**Note on the 7B repair-0 row:** in the first run `e03_regex` errored with `HTTP Error 404: Not Found` from Ollama
(no model answer). After fixing the runner, **only that one task was re-run** (2026-12-16, same settings, `--resume --only e03`).
It got a real answer and **failed the regex check** (missing the digit counts 3/4 and hyphen), so the score is unchanged
at 14/18 but is now a genuine fail, not an error. The other 17 tasks are from the original run. Timing for this row is
**not clean**: Ollama was shared with other sessions during the re-run, the model load alone took 583 s and the task 599 s,
which inflates "Avg s/task" (50.0 -> 83.3) and moves the median decode speed (2.82 -> 2.89); ignore those two figures.
Free RAM at the re-run start was 2083 MB (5091 MB at task end). The original 7B r0 run did not record free RAM.

What the numbers support: on these 18 tasks the 7B passed 14 and the 1.5B passed 7 (2x). Repair attempts
(`-Repair 2`) changed nothing for the 7B: the same 4 tasks failed and each repair attempt produced an output with
the identical token count and the identical assertion failure, i.e. feeding back the error did not help here.

## 2. Speed and memory (`eval/bench.py`, 3 repeats, medians)

| Model | Date | Free RAM before (MB) | Cold load (s) | Model RAM (MB, /api/ps) | Decode tok/s, short prompt (67 tok) | Decode tok/s, long prompt (3093 tok) | Prefill tok/s, long prompt | num_ctx |
|---|---|---|---|---|---|---|---|---|
| qwen2.5-coder:1.5b | 2026-12-15 17:22 | 1551 | 2.9 | 1207 | 29.37 | 10.02 | 51.5 | 8192 |
| qwen2.5-coder:7b | 2026-12-15 17:26 | 4342 | 37.3 | 5009 | 5.16 | 2.96 | 13.0 | 8192 |

Noise, stated plainly:
- The 1.5B decoded at 11.5 tok/s median during the eval run and 29 tok/s (short prompt) in bench.py; the 7B at
  2.8 and 4.5 tok/s in the two eval runs vs 5.2 here. Same model, same machine, different background load.
- Decode speed drops sharply with a long prompt (7B: 5.2 -> 3.0 tok/s; 1.5B: 29 -> 10). A 3,000-token prompt took
  roughly 60 s (1.5B) to 240 s (7B) just to prefill (3093 tokens / 13 tok/s for the 7B). Large-context coding on
  this machine is slow with the 7B.
- **bench.py bug found and fixed:** the first version sent the identical long prompt every repeat; Ollama reuses its
  KV cache for an identical prefix, so repeats reported ~27,000 tok/s prefill (nonsense). `bench.py` now prepends
  a unique line to each repeat, and the table above is from the fixed script (first repeat of the broken run was
  ~45 tok/s for the 1.5B, consistent with the fixed numbers).
- Free RAM was 1.5 GB (before the 1.5B run) and 4.3 GB (before the 7B run). With a 5 GB model resident and
  only a few GB free, Windows may page; I did not measure paging.

## 3. Where local models are weaker than large hosted models (only what was measured here)

I did not run any large hosted model on this benchmark, so **no head-to-head number exists** and I make no claim about how
much better or worse any hosted model scores. What the local failures show:

7B (qwen2.5-coder:7b) failed 4 of 18 in both runs (same ones, repair did not fix them):
- `w03_wordfreq` (write): hidden test failed. r0: `top_words("don't stop, don't", 1)` wrong; r2 (after two repairs):
  `top_words("b a b a c", 3)` wrong, i.e. the "count descending, then word ascending" tie-break or apostrophe words were
  not handled by the first answer, and the repairs did not fix it.
- `f02_mutable_default` (fix): the visible test passes but the hidden check
  `add_tag('y', ['x'])` must return `['x','y']` without mutating the input; the model's fix did not satisfy the docstring
  ("must not modify the input list"). It fixed what the visible test showed, not the stated contract.
- `f04_slugify` (fix): still failed `slugify('  A  b--c ') == 'a-b-c'` after two repairs, i.e. it did not collapse runs
  of non-alphanumerics and strip edge hyphens as the docstring says.
- `e03_regex` (explain): answer lacked the digit counts (3 / 4) and the word hyphen/dash per the regex check (this
  check is weak, see EVAL.md; also failed in the repair-0 re-run).

1.5B failed 11 of 18, including very easy ones: `w01_fizzbuzz`, two refactors (`r01_area`, `r02_cart`: it changed or
dropped the names that had to stay importable: `ImportError: cannot import name 'area_circle'`, `'new_cart'`),
`w06_config` (KeyError: 'default'), three of five fixes, and `e02_default_arg`. Cheap to run (about 1.1 GB, 13 s/task)
but unreliable for anything beyond trivial edits.

Patterns supported by these failures: the 7B tends to satisfy the example it is shown rather than the full written
contract (f02, f04, w03 edge cases), and the self-repair loop did not rescue any task. Everything else (long
multi-file context, agentic tool use, large repos, reasoning quality vs large hosted models) was **not measured**.

Not measured: **qwen2.5-coder:14b** (not installed, too large to download here), **llama.cpp directly vs Ollama**
(all runs went through Ollama; Ollama's runner is llama.cpp-based but I did not compare speeds), GPU/NPU, other
quantizations, other languages, and any hosted model.

## 4. Caveman-style "say less" prompt on the local 7B

What was tested: the output-style rules of the [caveman project](https://github.com/JuliusBrussee/caveman)
(README, "Say less: the caveman voice"). I did **not** install its CLI (telemetry, rewrites agent configs); I read the
README only. The system prompt used is my transcription of that README's rule table (answer first, one idea per
sentence, drop articles but never negations/numbers, code verbatim, no filler), about 150 tokens. The shipped rules
file reportedly costs ~1,160 input tokens per request (README), so **my version understates the real rules' input
cost**. Script: `eval/caveman_test.py`, raw output `eval/results/caveman_test.json`.

Setup: qwen2.5-coder:7b, temperature 0, seed 7, `/api/chat`, 5 coding questions in the style of the explain/refactor tasks
(word limits removed from the prompts so the baseline is not already short), plain system prompt
("You are a helpful coding assistant.") vs the caveman rules. Free RAM before: 1190 MB. No answer hit the 400-token cap.

| Prompt | Plain: generated | Caveman: generated | Plain: input | Caveman: input | Answer still correct (read by eye) |
|---|---|---|---|---|---|
| e01 complexity | 212 | 22 | 85 | 238 | Correct but terse: says O(n^2), "use set"; no code |
| e02 default arg | 341 | 15 | 86 | 239 | Technically correct ("default list mutable... use None") but no explanation of why |
| e03 regex | 79 | 50 | 64 | 217 | **Worse: garbled the structure** ("three digits, hyphen, two more sets of three digits...", which is not 3-3-4); plain was right |
| r03 style | 265 | 59 | 78 | 231 | Correct; kept the code and a one-line reason |
| r02 cart class | 381 | 32 | 105 | 258 | Shallow list of generic pros/cons; correct but thin |
| **Total** | **1278** | **178** | **418** | **1183** | |

Correctness was judged by me reading the answers (by eye, 5 samples), not by an automatic check.

Conclusion:
- Output tokens fell 86% (1278 -> 178) and each request carried ~153 more input tokens (418 -> 1183 total, +765).
  Total tokens (in+out) fell from 1696 to 1361 (-20%), but this is mostly because the answers lost content
  (explanations, example code), not because the same information was said in fewer words. One of five answers (e03)
  became wrong, and two more lost the "why". A tiny model follows "say less" very literally.
- On a free local model tokens cost only time. I did not time these runs, so I make no wall-clock claim; roughly,
  decoding is slower per token than prefill on this CPU, so fewer output tokens would save time, but the saved time
  was not measured and the quality drop would have to be acceptable.
- This mostly matters for paid APIs billed per token. With the real ~1,160-token rules file the input cost would be
  higher than measured here; the README itself says the shorter answers save nothing if billed per request.
- The project's "read less" proxy savings (fewer tool-output tokens) were **not measured**: they need the proxy and
  an agent session, which I did not install or run. Sample size here is 5 prompts on one model, so it is an anecdote.

## 5. Cross-check (several models) vs one model (`eval/panel_bench.py`, 2026-12-23)

12 public questions, each "what exactly does this Python 3 snippet print?" with one correct output, graded by exact
match. **One model** = qwen2.5-coder:7b alone. **Cross-check** = `tools/panel.py` with the members the engine picks
on this laptop: qwen2.5-coder:7b (lead) and llama3.2:1b. CPU only, nothing else running.

| | Correct | Time per question | Model calls per question |
|---|---|---|---|
| One model | 12/12 | 26 s (median ~27 s) | 1 |
| Cross-check | 12/12 | 308 s (129 s to 949 s) | 4 to 7 |

What this shows, and what it does not:
- **No accuracy gain was measured.** The questions were too easy for the 7B model, so there was nothing to fix.
  This is not evidence that cross-checking helps or hurts on hard questions; that needs harder tasks.
- **It is about 12 times slower here.** The small second model is weak: it gave a wrong or no clear answer on 7 of 12
  questions, which forced a second round each time.
- **The confidence label is what it adds.** Replaying the recorded answers through the final rules, it says
  "Confident" on 4 questions (5, 7, 8, 9), all with both models right, and "Not sure" on the other 8. It never said
  "Confident" where a model was wrong. It is cautious: on question 12 the small model was right but buried the
  value mid-sentence, so it counts as unconfirmed.
- Two rule bugs were found by this run and fixed after it, each with a unit test: a model's grouping could merge
  "-2" with "evaluates to 1", and "2" was taken to agree with "2.5" (question 2 was labelled "Confident" in the
  run). The 308 s timing is from the run before those fixes; the fixes do not change the number of model calls.
- Worth it on this laptop only for a question where being wrong is costly; use Ask otherwise. With a hosted model
  key set, the panel adds that model as a second, stronger family, which should matter more than the 1B model; not
  measured yet.
