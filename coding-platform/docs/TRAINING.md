# Fine-tuning a coding model on your own code

Status: the kit (`train/mkdata.py`, `train/kaggle_train.py`, `scripts/load-finetune.ps1`) is written but the
GPU part has **not been run yet** (this laptop has no GPU). Treat the first run as a test.

## What it can and cannot do (7B model)
- **Can:** teach the model your naming, structure, libraries, commit/task style and house conventions, so it
  needs less prompting for *your* kind of code.
- **Cannot:** make a 7B model reason like a large frontier model, or learn skills your data does not contain.
  Small or noisy data can make it *worse* (it memorises your repos and forgets general ability).
- Do **not** train on outputs of Claude or other hosted models: that is against their terms. Use your own code only.
- No gain is real until you measure it (see "Did it work?").

## How much data
| Verified examples | Realistic effect |
|---|---|
| under ~300 | style/format only; benchmark gain unlikely |
| ~300-1,000 | some style adaptation; measure carefully |
| 1,000+ **test-verified** | a useful start |

One example = one commit (task text + files before -> files after). Quality beats count: `--verify` drops commits
whose tests fail.

## 1. Build the dataset (on this laptop)
Only repos you own or have the right to train on. `--verify` runs your test command inside your repo's code at
every commit, so use it only on repos you trust. Plain `python` may not be on PATH inside that subprocess, so
give the full path:

```powershell
D:\kd ai\ai\venv\Scripts\python.exe "D:\kd ai\train\mkdata.py" mine --repo D:\code\proj1 --repo D:\code\proj2 --out "D:\kd ai\train\data\mine.jsonl" --verify "D:\kd ai\ai\venv\Scripts\python.exe -m pytest -q"
```
(If the verify path has spaces, keep the quotes as shown.) Output: `mine.train.jsonl` and `mine.valid.jsonl` (~5%
validation). The script prints how many commits were dropped and why, and warns if there are under 300 examples.
Open a few lines and read them: you are about to teach the model exactly this.

## Rules (read these)
- **Licences:** only repos you own or hold rights to. Third-party/GPL code in your repos is your responsibility.
- **Privacy:** keep the Kaggle dataset **PRIVATE**. The miner drops commits that look like they contain secrets,
  but it is a regex, not a guarantee. Skim the data for keys, names, customer data.
- **Do not mix `eval/tasks.py` (or its solutions) into training data.** The 18-task benchmark is private; if the
  model trains on it, the before/after comparison becomes meaningless. Do not mine a repo that contains it.

## 2. Train on Kaggle (free GPU)
Quota (roughly 30 GPU-hours/week on T4/P100) and limits are **not guaranteed**: check Kaggle's current
"Settings -> Account / GPU quota" page before planning.
1. kaggle.com -> **Datasets -> New Dataset** -> upload `mine.train.jsonl` and `mine.valid.jsonl` -> **Private**.
2. **Code -> New Notebook** -> *Add input* -> your dataset. Right panel: **Accelerator = GPU (T4 x1 or P100)**,
   **Internet = On** (phone verification may be required).
3. Open `train/kaggle_train.py`, paste each `# %%` block into its own cell, run top to bottom.
4. **First run with `MAX_STEPS = 60`** (smoke test). It must finish, show loss going down, and write a GGUF.
   Fix any version/argument error here, not in a long run. Check the "trained-on text starts with" line: it
   should begin at the answer, not the task.
5. Real run: `MAX_STEPS = None`, `EPOCHS = 1` (2 at most). Watch the `valid_loss` lines; the script warns if it
   rises while training goes on (overfitting) -- then stop and use fewer steps or more data.
6. After the last cell, open the notebook **Output** tab and download the `.gguf` (about 4-5 GB). Kaggle
   sessions end after a time limit, so download before closing; sessions also lose files when they reset.
   Colab works the same way; change the paths in cell 2.

## 3. Load it locally
```powershell
D:\kd ai\scripts\load-finetune.ps1 -Gguf D:\Downloads\unsloth.Q4_K_M.gguf -Name my-coder -DryRun   # preview
D:\kd ai\scripts\load-finetune.ps1 -Gguf D:\Downloads\unsloth.Q4_K_M.gguf -Name my-coder
```
It copies the file to `ai\models-custom\`, writes a Modelfile (Qwen ChatML template, `num_ctx 8192`) and runs
`ollama create` against `ai\ollama-models`. Expect CPU speed similar to `qwen2.5-coder:7b` (same size).

## 4. Did it work? (the only question that matters)
```powershell
D:\kd ai\scripts\ai.ps1 eval -Model qwen2.5-coder:7b
D:\kd ai\scripts\ai.ps1 eval -Model my-coder
```
Compare pass rates on the private 18 tasks. With 18 tasks, a difference of 1-2 tasks is noise. Also try a few
real tasks from your own work. **If there is no clear gain, say so and keep the base model**; a fine-tune that
is not better is a cost, not an asset. Only if it wins, set `"fast": "my-coder"` in `config/models.json`
(keep the old value so you can switch back).

## Troubleshooting
- `unexpected keyword argument` (`tokenizer`, `max_seq_length`, ...): Unsloth/TRL versions moved; the script
  picks names by signature, but check `trl.__version__` and the current Unsloth notebooks.
- Out of memory: lower `MAX_SEQ_LEN` (2048) or keep `BATCH = 1`.
- GGUF export fails: it needs Internet and builds llama.cpp; save the LoRA adapter (last lines of the script)
  first so you do not lose the training.
- The model rambles or never stops in Ollama: the Modelfile template/stop tokens must match ChatML; do not edit
  them unless you know why.

## Open-source candidates (not cloned; metadata read from the GitHub API on 2026-12-15)
Only if you want general Python practice on top of (or instead of) your own code. Re-check the licence file in
each repo before cloning, keep a list of what you used (name, licence, commit), and keep the dataset private.
Commit counts are the whole history; `mkdata.py` keeps only small, well-described, test-passing commits, so
expect a small fraction. `--verify` re-runs the tests per commit and is slow on this CPU; install the repo's
test dependencies in a venv first.

| Repo | Licence (GitHub-reported) | Commits | Test suite |
|---|---|---|---|
| psf/requests | Apache-2.0 | ~6,500 | `tests/` (pytest) |
| pallets/click | BSD-3-Clause | ~3,400 | `tests/` (pytest) |
| python-attrs/attrs | MIT | ~1,900 | `tests/` (pytest) |
| Textualize/rich | MIT | ~4,500 | `tests/` (pytest) |
| more-itertools/more-itertools | MIT | ~2,600 | `tests/` (unittest/pytest) |

This teaches general library-style Python, not your style, and may not move the private eval at all.

## Distilling a big open model into the local 7B

`train/distill.py` asks a big open-weight model (through the gateway) to write a solution plus tests for generic coding prompts, runs the tests, and keeps only passing pairs as training data (same format as `mkdata.py`, so `kaggle_train.py` takes it unchanged).

```powershell
scripts\ai.ps1 gateway
& "D:\kd ai\ai\venv\Scripts\python.exe" train\distill.py --teacher groq:openai/gpt-oss-120b --prompts train\prompts\seed.txt --samples 3
```

- **You must clear the teacher first.** Open `train/teachers.json`. The weights licences there (gpt-oss-120b and Qwen3-Coder are Apache-2.0 on their Hugging Face pages, read 2026-12-15) are not the same as the hosting provider's terms. Read the provider's terms about training on outputs, then set `provider_terms_checked` to `true`. The script refuses until you do. Never use Claude, GPT or other closed-model outputs.
- **Only generic prompts go out.** The seed file has 42 original tasks. Never feed it text from your own repos. Prompts overlapping the private benchmark are dropped automatically.
- **Honest limits.** The teacher writes its own tests, so this removes broken code, not wrong ideas. 42 prompts x 3 samples gives at most about 100 examples, which is under the ~300 needed even for style. Add more prompts before training, and mix with your own mined data.
- **Not run yet.** No provider key is set, so only the licence gate and helper functions are tested (`tools/tests/test_distill.py`). Judge any result with the 18-task eval before and after.

## Dataset status

The mined datasets (`train/data/`, `train/upload/`) are personal and are not part of this repository. Build your own with `mkdata.py` and `filter_author.py`.
