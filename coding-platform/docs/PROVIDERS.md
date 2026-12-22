# Free LLM providers for the gateway

Source of truth for the list is [`config/providers.json`](../config/providers.json) (priority order, top = tried first). Everything here was read from each provider's **own** docs/pricing pages on **2026-12-15**; free tiers change often, so re-check before relying on a number. Nothing below says anything about speed or answer quality: none of it was measured.

`verified = yes` means base URL, free tier and training policy were all read from official pages. `no` means at least one could not be verified (the reason is in each entry's `verified_note` in providers.json).

## Where the extra candidates came from

The GitHub list [mnfst/awesome-free-llm-apis](https://github.com/mnfst/awesome-free-llm-apis) (read 2026-12-15) was used only to find names; every entry was then checked on the provider's own page, and anything I could not confirm there is marked unverified. (`cheahjs/free-llm-api-resources` returned 404.) The list disagrees with Groq's official page: it says 30 RPM / 1,000 RPD, the Groq page I read says 10 RPM / 100 RPD, so providers.json keeps the lower official figure.

## Providers in the gateway

| # | Provider | Sign-up | Key env var | Free limits (read 2026-12-15) | Trains on prompts? | Commercial use | Coding models free right now | Verified |
|---|----------|---------|-------------|-------------------------------|--------------------|----------------|------------------------------|----------|
| 1 | cerebras | cloud.cerebras.ai | `CEREBRAS_API_KEY` | **No permanent free tier.** $5 trial credit (needs a verified payment method), expires after 30 days. Trial: gpt-oss-120b 5 RPM / 1M tokens per day; qwen-3.8-27b 300 RPM | not verified (assumed no) | not verified | gpt-oss-120b, qwen-3.8-27b | no |
| 2 | groq | console.groq.com | `GROQ_API_KEY` | gpt-oss-120b, gpt-oss-20b, qwen3.8-27b: 10 RPM, 100 RPD, 8K TPM, 200K TPD | not verified (assumed no) | not verified | gpt-oss-120b, qwen3.8-27b | no |
| 3 | sambanova | cloud.sambanova.ai | `SAMBANOVA_API_KEY` | 20 RPM / 20 RPD (**not re-verified**, from earlier summary) | not verified | not verified | deepseek, qwen, llama (names unconfirmed) | no |
| 4 | nvidia (build.nvidia.com) | build.nvidia.com | `NVIDIA_API_KEY` | 20 RPM (**unverified**; official quickstart gives no number) | **Treated as yes**: NVIDIA API Trial Terms (quoted in Kilo/OpenCode docs) say use is logged "to improve NVIDIA products and services" | trial use only | Nemotron, others on catalog | no |
| 5 | openrouter-free | openrouter.ai | `OPENROUTER_API_KEY` | `:free` models: 20 RPM, 50 RPD (1,000 RPD after >= $10 of credits ever bought) | depends on upstream provider + your OpenRouter privacy setting; not verified | not verified | whichever `:free` models are listed (qwen-coder, glm, deepseek, gpt-oss variants change often) | no |
| 6 | cloudflare | dash.cloudflare.com (Workers AI) | `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID` | 10,000 Neurons/day (Free and Paid plans), resets 00:00 UTC. Not a request count, so no `rpd` | not verified | not verified | qwen2.5-coder-32b-instruct, gpt-oss-120b/20b, llama-3.3-70b (all draw from the same neuron budget) | no |
| 6a | vaaya | vaaya.ai/free-llm-api (GitHub login, account >= 90 days old) | `VAAYA_API_KEY` | 30 RPM, 200,000 tokens/day (resets 00:00 IST), no card | **no** (official page: never used for training, host does not keep prompts) | small/internal use ok, not steady production | gpt-oss-120b, deepseek-v4-flash (1M ctx), gemma-4-26b, gpt-oss-20b | **yes** |
| 6b | axforge | axforge.ai (EU, Sweden/Spain) | `AXFORGE_API_KEY` | 3M tokens per 30 days shared, 1 concurrent call, **card check required** (not charged) | **no** (official: in-memory only, never logged, never trained on) | not stated | qwen3.8-27b, deepseek-v4.1-flash, glm-5.3-flash, mimo-v2.6-flash | no (base URL only from the GitHub list) |
| 7 | mistral | console.mistral.ai | `MISTRAL_API_KEY` | free "Experiment" plan, 2 RPM (**not re-read**) | yes (kept `true`, **not re-read**) | not verified | mistral-large 4, small 4, magistral; **Codestral 25.08 is deprecated since 2026-11-30, retires 2026-12-31** | no |
| 8 | gemini | aistudio.google.com | `GEMINI_API_KEY` | exists, but numbers are only shown inside AI Studio now; 5 RPM / 20 RPD in the file are **unverified** | yes on free tier (kept `true`, not re-read) | not verified | gemini-*-flash | no |
| 9 | kilo | app.kilo.ai | `KILO_API_KEY` | free models need no credits; anonymous 200 requests/hour per IP (about 3/min); account limits not stated | **yes** - free models route to NVIDIA trial endpoints and `kilo-auto/free` "may route to providers that log prompts and use them to improve their services" | not stated | Nemotron 3 Ultra, Nemotron 3.5 Super VL, `kilo-auto/free` (list changes) | **yes** |
| 10 | opencode-zen | opencode.ai | `OPENCODE_API_KEY` | free models exist; rate limits and whether a key needs credits are **not stated** | **yes for several free models** (Big Pickle, Tidepool, Iceman, Flint train; Nemotron free = NVIDIA logging; Muse Ember and SubQ Savant: not trained, kept 30 days/reviewable) | not stated | deepseek-v4.1-flash-free, mimo-v2.6-flash-free, big-pickle, hy4-flash-free, ... | **yes** (what is stated), limits unknown |
| 11 | zai (Z.ai / GLM) | z.ai/model-api | `ZAI_API_KEY` | GLM-4.7-Flash, GLM-4.5-Flash, GLM-4.6V-Flash are free; only per-plan concurrency limits are described, no RPM/RPD number | not found in docs; treated as yes | not stated | glm-4.7-flash, glm-4.5-flash (filtered to these only so no paid GLM is called) | no |
| 12 | cohere | dashboard.cohere.com | `COHERE_API_KEY` | trial key: 20 RPM and **1,000 calls per month** | not verified; treated as yes | **No.** trial keys are not permitted for production or commercial use (cohere.com/pricing FAQ) | North Mini Code, Command A (names from the rate-limit table) | no |
| 13 | hyperbolic | app.hyperbolic.ai | `HYPERBOLIC_API_KEY` | docs show a "Free Tier" plan with 60 RPM; unclear if inference works without a deposit | not found; treated as yes | not stated | qwen-coder, deepseek (unconfirmed) | no |
| 13a | gonka-broker | app.gonkabroker.com | `GONKA_API_KEY` | at least 1M tokens/month (renews on the 1st), no card, rate-limited on free funds | not found; treated as yes | not stated | DeepSeek V4 Flash, MiniMax M2.7, GLM-5.3-Flash | no (policy unread) |
| 13b | runcrate | runcrate.ai (GitHub login) | `RUNCRATE_API_KEY` | weekly allowance on five models (per the GitHub list only) | unknown; treated as yes | unknown | DeepSeek-V4.1-Flash, GLM-5.3(-Flash), Qwen3.8-Flash, gpt-oss-120b | no (own page not confirmed) |
| 14 | local-ollama | ollama.com | none | your hardware | no (local) | yes | qwen2.5-coder 14b/7b/1.5b | yes |

Order rule: non-training first (1-6), training tiers after (7-13), local last. The gateway skips every provider flagged `trains_on_prompts` unless `AI_ALLOW_TRAINING_TIERS=1`, and skips any provider whose key env var is not set.

## Checked and NOT added (no usable free tier found)

| Provider | What the official page says | Source |
|----------|----------------------------|--------|
| Hugging Face Inference Providers (router.huggingface.co/v1) | Free users get **no monthly credits**; credits must be purchased or you need PRO ($2/month of credits) | huggingface.co/docs/inference-providers/pricing |
| Together AI | rate-limit page describes serverless demand limits only; no free tier or free models mentioned | docs.together.ai/docs/serverless/rate-limits |
| Fireworks | account page: accounts with no payment method/credits are capped at 10 RPM, but a free serverless allowance is not documented | docs.fireworks.ai/guides/quotas_usage/account-quotas |
| Chutes | pay-as-you-go prepaid credits only | chutes.ai/pricing |
| Novita | rate limits by top-up tier (T1-T5); no free tier found | docs.novita.ai/guides/llm-rate-limits |
| DeepInfra | pay per token; no free tier found on the pricing page | deepinfra.com/pricing |
| DeepSeek, Moonshot/Kimi | paid APIs; no recurring free quota found | platform.kimi.ai, api-docs.deepseek.com (search only) |
| Alibaba Model Studio (DashScope) | new-user free quota of ~1M tokens per model, valid 90 days from activation, not an ongoing free tier | alibabacloud.com/help/en/model-studio/model-pricing |
| Mistral Codestral dedicated endpoint (codestral.mistral.ai) | the docs now show Codestral 25.08 **deprecated** (retires 2026-12-31) and no free dedicated endpoint was found | docs.mistral.ai/models/codestral-25-08 |
| LLM7.io | official site now advertises pay-as-you-go from $5 with keys from dash.llm7.io; the old keyless "free turbo" tier is only described by third-party pages, so it is not added | llm7.io |
| OVHcloud AI Endpoints | free **anonymous** tier, 2 requests/min per IP per model, no key (OVH blog); keys require a Public Cloud project with a payment method. Data not used for training. The gateway skips non-local providers without a key, so it cannot use this until `tools/gateway.py` supports keyless providers (base URL per the GitHub list: oai.endpoints.kepler.ai.cloud.ovh.net/v1; models incl. gpt-oss-120b, Qwen3.5-397B) | ovhcloud.com/en/public-cloud/free-ai-api |
| ModelScope, SiliconFlow | free models but need mainland-China style real-name verification (per the GitHub list; not tested) | list only |
| Inpherio | free tier only for tiny models (0.8B-2B); not useful for coding | list only |
| Aion Labs | roleplay-specialised models, 20K tokens/day, card verification | list only |
| GitHub Models | retired 2026-07-30 (task instructions) | - |

These were not tried with a real key, so "no free tier found" means "not documented as free on the official page I read", not "proven impossible".

## How to add a key

Keys live only in environment variables; never put them in a file and never commit them. Open PowerShell and run, once per provider (replace the name and paste your key):

```powershell
[Environment]::SetEnvironmentVariable('GROQ_API_KEY','<paste>','User')
```

Cloudflare also needs your account id:

```powershell
[Environment]::SetEnvironmentVariable('CLOUDFLARE_ACCOUNT_ID','<paste>','User')
```

Then restart the gateway (and any terminal that was open) so it sees the new variable. A provider with no key is skipped, so you can add them one at a time. To use the training tiers, also set `AI_ALLOW_TRAINING_TIERS` to `1` (see below).

## Privacy

Providers flagged `"trains_on_prompts": true` in providers.json may log your prompts and use them to improve their models or products, so the gateway **skips them unless `AI_ALLOW_TRAINING_TIERS=1`**. Each entry's `training_evidence` field records what was read and where. Checked against official pages on 2026-12-22 (search excerpts and page summaries, not full legal text):

| Provider | Finding | Flag |
|---|---|---|
| nvidia | trial terms: content used "to improve NVIDIA products and services" | trains |
| gemini | free tier: used to improve products and ML; human reviewers may read it (not in the EEA, Switzerland, UK) | trains |
| mistral | may be used for training; opt out in the Admin panel | trains |
| cohere | trial keys used for training; opt out in dashboard settings | trains |
| kilo, opencode-zen | some free models are free in exchange for training/logging | trains |
| requesty | its own training limited to free-plan accounts | trains |
| freeinference | all prompts may be logged; derived data may be published | trains |
| vercel-ai-gateway, routeway, aihubmix, gonka-broker, runcrate | no clear statement for the free models' upstream providers | flagged (unclear) |
| zai | API terms: consumer-data training does not apply to API (business) use | **not flagged** (changed) |
| hyperbolic | inference input not stored, never used for training | **not flagged** (changed) |
| scaleway | prompts not used for training | **not flagged** (changed), but see spend risk |

**Spend risk.** A provider with `spend_risk_level` (Scaleway: billed after the first 1M free tokens, which the gateway cannot cap) is skipped unless `AI_ALLOW_SPEND_RISK=1`, whatever its training flag.

**OpenRouter free models** depend on your account's privacy settings: some free models state that prompts may be logged and used to improve the model. Turn off training/logging providers for free models in your OpenRouter privacy settings before sending private code. Do not send secrets, customer data or proprietary code through any cloud provider whose terms you have not read; use `AI_LOCAL_ONLY=1` (local-ollama only) for that.

## Changes made to existing entries

- cerebras: rpm 30 -> 5 and models updated; the official page says there is no permanent free tier (30-day $5 trial).
- groq: qwen 32b pattern replaced by qwen3.8-27b (the only qwen in the current limits table).
- nvidia: `trains_on_prompts` false -> true (see above).
- 2026-12-22: zai, hyperbolic, scaleway `trains_on_prompts` true -> false after reading their official privacy pages; scaleway is now held back by the spend-risk opt-in instead.
- mistral: Codestral moved to last because it is deprecated.
- All entries got `verified`, `checked` and `verified_note` fields; most existing ones are `verified: false` because only some numbers were re-read.

## Not verified / open questions

- Training and commercial-use terms of cerebras, groq, sambanova, openrouter models, cloudflare, cohere (training), zai, hyperbolic.
- sambanova limits, gemini free numbers, mistral free-plan limits, cloudflare rpm, nvidia rpm.
- Cohere's OpenAI-compatibility base URL and Hyperbolic's base URL (taken from memory).
- Kilo and OpenCode Zen: exact free rate limits per account; whether OpenCode's `/models` endpoint is public (the gateway's model discovery may fail there).
- Keyless mode (OVH, Kilo) is supported by the gateway since the `keyless` patch; see "Keyless providers". Anonymous limits are per IP and were not tested against the real services.
- Cohere's 1,000 calls/month and Cerebras' 30-day credit expiry are not modelled by the gateway (it only has rpm/rpd).

## Keyless providers

`ovhcloud` and `kilo` carry `"keyless": true` in providers.json. They answer anonymous requests (OVH: 2 requests/min per IP per model; Kilo: 200 requests/hour per IP), so they need no account or key.

How the gateway treats `keyless`:

- `Pool.usable()` accepts a provider with no key when `keyless` is true (patched 2026-12-15 in `tools/gateway.py`). Without the flag a cloud provider with no key is still skipped.
- No `Authorization` header is sent when there is no key. If you do set the provider's key variable (`OVH_AI_ENDPOINTS_KEY` or `KILO_API_KEY`), the header is sent and the higher keyed limits apply.
- Anonymous limits are per IP, so a 429 puts the provider on cooldown and the next provider is used. Both behaviours are covered by tests in `tools/tests/test_gateway.py`.
- Keyless providers are still subject to the training opt-in: Kilo is flagged `trains_on_prompts: true`, so it is skipped unless `AI_ALLOW_TRAINING_TIERS=1`. OVH is not flagged.
- LLM7 (keyless `turbo` models, no published limits) was left out on purpose.

## Added 2026-12-15 (second pass, from github.com/nejib1/free-llm and mnfst/awesome-free-llm-apis)

Those lists were used only for names; the rows below come from each provider's own page.

| Provider | Key env | Free allowance | Training | Verified | Notes |
|---|---|---|---|---|---|
| regolo | `REGOLO_API_KEY` | 30-day trial, 1M tokens/day, no card | no (Zero Data Retention per pricing page) | yes | trial only; then pay-as-you-go; EU |
| requesty | `REQUESTY_API_KEY` | 200 requests/day on free models, no card, no expiry | unknown, treated as yes | no | restricted to free models, cannot spend money |
| vercel-ai-gateway | `AI_GATEWAY_API_KEY` | $5/month credit on eligible models | yes (ZDR not on free credits) | no | dollar budget, not modelled |
| scaleway | `SCW_SECRET_KEY` | 1M tokens once, then paid | unknown, treated as yes | no | **bills after the free 1M tokens** |

Checked and not added: **Inception Labs** (docs say the Mercury API is winding down, available only through 2026-12-28), **OrcaRouter** (own pages show a free router but I did not confirm base URL or limits).

Named on the lists but **not checked** by me (candidates for a later pass): AIHubMix, AetherComputee, Routeway, Plugsky, Token Harbor, FreeInference, Inferbase, Pollinations, GrexLabs, SEA-LION, OpenTyphoon, Kado, Sail Research, IBM watsonx Lite, Friendli, Moark (Gitee AI), AMD Token Lab. Several are unknown small resellers; do not trust them with private code without reading their terms.

### Third pass (2026-12-15)

Added: **routeway** (official docs: `:free` models, 20 RPM / 200 RPD, base `https://api.routeway.ai/v1`; the list's "5 RPM" was wrong), **aihubmix** (official blog: `-free` models, no card, base `https://aihubmix.com/v1`; limits not on the page), **freeinference** (official home page: base URL and no-card sign-up; no numbers or policy). All three are `verified: false` and treated as training tiers.

Checked and not added:

| Provider | Why |
|---|---|
| Plugsky | free plan covers only its own `micro`/`lite` models (32K input / 2K output cap), too small for coding |
| Sail Research | $5/month credit needs a payment method attached |
| Pollinations | pay-as-you-go ("Pollen") with no plain free allowance on its docs |
| SEA-LION, Typhoon (OpenTyphoon) | free keys exist (10 req/min; 200 req/min) but the models are regional-language models, not coding models |
| AetherComputee | home page claims 5M tokens/day free, but I found no base URL or terms on pages I read |
| Token Harbor | pricing page shows a rolling 7-day free allowance, but no base URL or limits found |

Still unchecked from the lists: Inferbase (no official page found), Kado, IBM watsonx Lite (card), Friendli, Moark (Gitee AI), AMD Token Lab, Zro, CheapLLM, SimpleLLM, BazaarLink, Kiosapi, MegaNova, LLMTR, Hanzo.

## Training-policy check of the flagged providers (2026-12-16)

Read from the provider's own terms/privacy pages (as search excerpts of those pages, not full-page reads). Nothing was found that justifies clearing a flag, so **all six stay `trains_on_prompts: true`**. Details are also stored per provider as `training_evidence` in providers.json.

| Provider | Finding | Page |
|---|---|---|
| requesty | **Confirmed training on free models.** Models offered free are labelled "Training Permitted Models" because the model provider trains on prompts; Requesty's own training is limited to free-plan accounts. | requesty.ai/terms, requesty.ai/privacy |
| freeinference | **Confirmed logging for research.** All prompts and responses may be logged; anonymized derived data may be published or open-sourced. | freeinference.org/terms (section 5) |
| routeway | Unclear. Routeway does not store prompts, but upstream providers may retain them under their own policies; no training statement. | routeway.ai/privacy, /terms |
| aihubmix | Unclear. Call records exclude prompt/output content; third-party providers follow their own policies; no no-training statement for free models. | aihubmix.com/legal/privacy |
| gonka-broker | Unclear. Does not log or store prompt content; third-party decentralized hosts are not described; no training statement. | gonkabroker.com, docs.gonkabroker.com/support/faq/ |
| runcrate | Unclear. The privacy page excerpt says it does not keep prompts "unless you ..." (cut off); no training statement read. | runcrate.ai/privacy |

## Spend risk

`scaleway` has `spend_risk` and `spend_risk_level: "paid_after_free"` in providers.json: it bills per token after the first 1,000,000 free tokens and the gateway cannot cap that. Use a key on an account with a low budget alert, or leave `SCW_SECRET_KEY` unset.
