# %% [markdown]
# # LoRA fine-tune of Qwen2.5-Coder-7B on YOUR OWN code (Unsloth, free Kaggle T4/P100 or Colab GPU)
#
# HONEST STATUS: this script was written on a CPU-only laptop and has NOT been run. Unsloth/TRL change their
# argument names between versions, so expect to fix a line or two on the first run. Do this in order:
#   1. Run with MAX_STEPS = 60 (smoke test, a few minutes). It must finish, show a falling loss, and produce a
#      GGUF without errors. Do not spend your GPU quota on a long run before this works.
#   2. Only then set MAX_STEPS = None and EPOCHS = 1..2 for the real run.
# Data: upload the files made by train/mkdata.py (<name>.train.jsonl + <name>.valid.jsonl) as a PRIVATE Kaggle
# dataset. Settings: Accelerator = GPU, Internet = On. Paste each "# %%" block into its own notebook cell.
# Fine-tuning specialises the model to your style/stack. It will not make a 7B model match a frontier model,
# and no gain is claimed until you measure it with the private eval (docs/TRAINING.md).

# %% Cell 1: install (restart the session if pip says to)
import subprocess, sys
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "unsloth"], check=True)
# Unsloth pins compatible torch/transformers/trl versions itself. If you hit API errors later, print versions:
#   import trl, transformers, unsloth; print(trl.__version__, transformers.__version__)

# %% Cell 2: settings (edit these)
MODEL_NAME = "unsloth/Qwen2.5-Coder-7B-Instruct-bnb-4bit"
DATA_GLOB = "/kaggle/input/*/*.train.jsonl"      # Colab: "/content/*.train.jsonl"
VALID_GLOB = "/kaggle/input/*/*.valid.jsonl"     # Colab: "/content/*.valid.jsonl"
MAX_SEQ_LEN = 4096         # mkdata.py caps examples at ~12k chars (~4k tokens); longer ones get truncated
MAX_STEPS = 60             # SMOKE TEST. Set to None for the real run and use EPOCHS below.
EPOCHS = 1                 # 1-2 is plenty; more mostly memorises a small dataset
LEARNING_RATE = 2e-4
LORA_R = 16
BATCH = 1                  # per-device; effective batch = BATCH * GRAD_ACCUM
GRAD_ACCUM = 8
EVAL_STEPS = 20 if MAX_STEPS else 50
OUT_DIR = "/kaggle/working/outputs"              # Colab: "/content/outputs"
GGUF_DIR = "/kaggle/working/gguf"                # Colab: "/content/gguf"
SEED = 3407

# %% Cell 3: load the 4-bit base model and attach LoRA adapters
from unsloth import FastLanguageModel  # import unsloth BEFORE trl/transformers

model, tokenizer = FastLanguageModel.from_pretrained(
    model_name=MODEL_NAME,
    max_seq_length=MAX_SEQ_LEN,
    dtype=None,            # auto: float16 on T4/P100, bfloat16 on Ampere+
    load_in_4bit=True,
)
model = FastLanguageModel.get_peft_model(
    model,
    r=LORA_R,
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    lora_alpha=LORA_R,
    lora_dropout=0,
    bias="none",
    use_gradient_checkpointing="unsloth",   # big VRAM saving; needed for 4k context on 16 GB
    random_state=SEED,
)

# %% Cell 4: load your JSONL and render it with the model's own chat template
import glob
from datasets import load_dataset

train_files, valid_files = sorted(glob.glob(DATA_GLOB)), sorted(glob.glob(VALID_GLOB))
assert train_files, f"no training file matched {DATA_GLOB} (did you add the dataset and enable it?)"
print("train files:", train_files, "| valid files:", valid_files)


def render(batch):
    # mkdata.py rows look like {"messages":[system,user,assistant], "meta":{...}}; "meta" is ignored here.
    return {"text": [tokenizer.apply_chat_template(m, tokenize=False, add_generation_prompt=False)
                     for m in batch["messages"]]}


train_ds = load_dataset("json", data_files=train_files, split="train")
train_ds = train_ds.map(render, batched=True, remove_columns=train_ds.column_names)
valid_ds = None
if valid_files:
    valid_ds = load_dataset("json", data_files=valid_files, split="train")
    valid_ds = valid_ds.map(render, batched=True, remove_columns=valid_ds.column_names)
print(len(train_ds), "train /", len(valid_ds) if valid_ds else 0, "valid examples")
if len(train_ds) < 300:
    print("WARNING: <300 examples: this will mostly teach style/format, not new skills. Expect little benchmark gain.")
if valid_ds is None or len(valid_ds) < 10:
    print("WARNING: tiny/no validation set: the overfitting check below will be unreliable.")
print(train_ds[0]["text"][:600])   # eyeball: should be ChatML (<|im_start|>system ... <|im_start|>assistant ...)

# %% Cell 5: trainer (argument names differ across TRL versions, so they are chosen by signature)
import inspect, torch
from trl import SFTConfig, SFTTrainer
from transformers import TrainerCallback

cfg_params = inspect.signature(SFTConfig.__init__).parameters
cfg = dict(
    per_device_train_batch_size=BATCH,
    gradient_accumulation_steps=GRAD_ACCUM,
    warmup_steps=5,
    learning_rate=LEARNING_RATE,
    lr_scheduler_type="linear",
    weight_decay=0.01,
    optim="adamw_8bit",
    logging_steps=1,
    seed=SEED,
    output_dir=OUT_DIR,
    report_to="none",
    fp16=not torch.cuda.is_bf16_supported(),   # T4/P100 have no bf16
    bf16=torch.cuda.is_bf16_supported(),
    dataset_text_field="text",
    packing=False,
    save_strategy="no",
)
if MAX_STEPS:
    cfg["max_steps"] = MAX_STEPS
else:
    cfg["num_train_epochs"] = EPOCHS
# newer TRL: max_length lives in SFTConfig; older TRL: max_seq_length in SFTConfig or in SFTTrainer
for k in ("max_length", "max_seq_length"):
    if k in cfg_params:
        cfg[k] = MAX_SEQ_LEN
        break
if valid_ds is not None:
    cfg.update(per_device_eval_batch_size=1, eval_accumulation_steps=4, eval_steps=EVAL_STEPS)
    cfg["eval_strategy" if "eval_strategy" in cfg_params else "evaluation_strategy"] = "steps"
if "dataset_num_proc" in cfg_params:
    cfg["dataset_num_proc"] = 2


class OverfitWatch(TrainerCallback):
    """Print validation loss at each eval and warn when it rises while training loss keeps falling."""
    def __init__(self):
        self.evals, self.last_train = [], None

    def on_log(self, args, state, control, logs=None, **kw):
        if logs and "loss" in logs:
            self.last_train = logs["loss"]

    def on_evaluate(self, args, state, control, metrics=None, **kw):
        ev = (metrics or {}).get("eval_loss")
        if ev is None:
            return
        self.evals.append(ev)
        print(f"[step {state.global_step}] train_loss={self.last_train} valid_loss={ev:.4f}")
        if len(self.evals) >= 3 and self.evals[-1] > min(self.evals) * 1.05 and self.evals[-2] > min(self.evals):
            print("WARNING: validation loss is rising while training continues = likely OVERFITTING. "
                  "Stop and use fewer epochs/steps, or add more (verified) data. A model that memorised "
                  "your repos will score worse on new tasks.")


# trainer kwargs by signature: processing_class (new TRL) vs tokenizer (old TRL)
tr_params = inspect.signature(SFTTrainer.__init__).parameters
tr_kwargs = dict(model=model, train_dataset=train_ds, eval_dataset=valid_ds, args=SFTConfig(**cfg),
                 callbacks=[OverfitWatch()])
tr_kwargs["processing_class" if "processing_class" in tr_params else "tokenizer"] = tokenizer
if "max_seq_length" in tr_params and not any(k in cfg for k in ("max_length", "max_seq_length")):
    tr_kwargs["max_seq_length"] = MAX_SEQ_LEN
trainer = SFTTrainer(**tr_kwargs)

# Loss only on the assistant answer (not on the task/prompt). Qwen ChatML markers:
from unsloth.chat_templates import train_on_responses_only
trainer = train_on_responses_only(
    trainer,
    instruction_part="<|im_start|>user\n",
    response_part="<|im_start|>assistant\n",
)
# sanity check: masked labels are -100, so the decoded training target must start at the assistant answer
sample = trainer.train_dataset[0]
print("trained-on text starts with:",
      repr(tokenizer.decode([t for t in sample["labels"] if t != -100])[:200]))

# %% Cell 6: train (smoke test first: MAX_STEPS=60)
stats = trainer.train()
print(stats.metrics)
if valid_ds is not None:
    print("final validation:", trainer.evaluate())

# %% Cell 7: quick sample from the tuned model (does it still answer sanely?)
FastLanguageModel.for_inference(model)
msgs = [{"role": "user", "content": "Write a Python function that returns the n-th Fibonacci number, iteratively."}]
ids = tokenizer.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt").to("cuda")
out = model.generate(input_ids=ids, max_new_tokens=200, do_sample=False)
print(tokenizer.decode(out[0][ids.shape[1]:], skip_special_tokens=True))

# %% Cell 8: export a Q4_K_M GGUF (needs Internet; builds llama.cpp; takes several minutes)
model.save_pretrained_gguf(GGUF_DIR, tokenizer, quantization_method="q4_k_m")
import os
for root, _, files in os.walk(GGUF_DIR):
    for f in files:
        if f.endswith(".gguf"):
            p = os.path.join(root, f)
            print(p, round(os.path.getsize(p) / 1e9, 2), "GB")
print("Download the .gguf from the Output tab (or the Colab file browser), then on the laptop run:\n"
      "  scripts\\load-finetune.ps1 -Gguf <path-to.gguf> -Name my-coder")
# Optional: also keep the small LoRA adapter (~150 MB) so you can re-export later without retraining:
# model.save_pretrained("/kaggle/working/lora"); tokenizer.save_pretrained("/kaggle/working/lora")
