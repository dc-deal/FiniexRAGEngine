# Prompt & LLM Stage (analysis)

How the retrieved context becomes a typed signal (ISSUE_6). The retrieval squeeze hands a small,
on-topic article set to the LLM, which scores the symbol's sentiment; the engine then wraps that
score with provenance into the outcome envelope.

## Prompt templates (versioned Jinja2 / Markdown files)

Prompts live as **Jinja2 Markdown** files under `prompts/`, one folder per prompt family:
`prompts/<name>/<name>_v<version>.md` (e.g. `prompts/crypto_sentiment/crypto_sentiment_v3.md`,
`prompts/forex_sentiment/forex_sentiment_v3.md`) — each pipeline type owns its wording; a
forex pipeline never runs on crypto phrasing. Each **pipeline declares which prompt it uses**
(ISSUE_33) via a `prompt` block in its constellation JSON — so prompts are swappable per
pipeline without touching code:

```json
"prompt": { "name": "crypto_sentiment", "version": "3" }
```

`PromptBuilder` (`core/llm/prompt_builder.py`) resolves that to
`prompts/crypto_sentiment/crypto_sentiment_v3.md` and renders the template with `query` and
the retrieved `articles`.

**Two prompt layers.** The builder searches the public `prompts/` and the private layer's
`configs_private/prompts/` (`AppConfigManager.get_prompt_dirs()`, see
[the config layers](../development/user_configs_overrides.md)). A family may continue privately
(`v1` public, `v2` private); the same version in both is refused at load, so `prompt_hash` always
means one text. A template missing from every layer stops the boot as a configuration refusal
(exit 2) naming the layers it searched — the usual cause is a private layer not pulled.
Front-matter keys beyond the identity are free-form and outside `prompt_hash` — e.g.
`abstain_marker`, the literal a prompt asks the model to open an abstaining reasoning with, so a
report can count abstentions without a schema field.

- The article-rendering **loop lives in the template** (`{% for a in articles %}`) and the
  empty-context fallback is a template `{% if %}` — so prompt wording *and* formatting stay in one
  reviewable file, out of Python. Markdown keeps it readable (GitHub-rendered), and LLMs parse the
  structure (headings / lists) well.
- The render context is `symbol`, `articles`, **`retrieved`** and **`now`** (timezone-aware UTC wall clock) — the
  "current time" anchor without which article timestamps are useless for age-weighting. **Ordering
  is template-owned** (v2 sorts newest-first via `|sort(attribute='published_at', reverse=true)`):
  presentation to the LLM is prompt behavior, so it stays versioned and hash-visible. v2 also
  surfaces each article's **source trust score** (`source_weight`, the operator's
  seriousness/reliability rating from the constellation's `sources[]`) with a one-line
  instruction to weigh accordingly.
- The Jinja2 env is `autoescape=False` (raw prompt text, not HTML) with `StrictUndefined` (a typo'd
  template variable fails loudly, not silently empty).
- **v3 (2026-08-23)** added the dedicated **`breaking_reason`** field — the LLM's purpose-built
  line for *why it broke*, at most ~25 words, event first, returned only when something is actually
  breaking (ISSUE_64 Phase 2). Both families moved together and `forex_sentiment` skipped v2, so one
  number describes the prompt generation across pipelines. v3 also renamed the template slot
  `{{ symbol }}` → `{{ query }}`: it has always been filled with the retrieval query
  ("Bitcoin BTC"), never the ticker. **The rename lives in the new files only** — an older template
  edited in place would change its `content_hash`, i.e. the `prompt_hash` recorded in every envelope
  it ever produced, so the builder binds `query` *and* `symbol` to the same value and
  `tests/llm/test_prompt_builder.py` pins every shipped hash.
- **v5 (2026-09-07, `crypto_sentiment` only)** fences the **retrospective channel** (ISSUE_30). The
  deep retrieval tier had been feeding older articles into a *current-mood* prompt unlabelled since
  2026-09-01 — measured at 1.39 deep articles per pass on Sundays, and observed as a 50-hour-old
  exchange-halt story sitting in ADAUSD's list. v5 splits the context into a **current news** block
  and a labelled **background** block, prints every article's **age in hours** beside its timestamp,
  and states that `sentiment_score`, `confidence` and `urgency` are scored from the current block
  only. Everything else is v4 verbatim, so the score distribution attributes to the fence and to
  nothing else.

  The split reads `retrieved` — `RetrievedArticle(article, retrieval_tier)` pairs from the retrieval
  seam (ISSUE_30) — via `selectattr('retrieval_tier', 'equalto', …)`. `PromptBuilder.build` takes it
  as an **additive keyword-only** parameter and, when a caller omits it, derives everything as
  `recent`: that is what v1–v4 assumed anyway, it keeps the name bound under `StrictUndefined`, and
  it means a future call site cannot silently render an *unfenced* v5. The background block renders
  only when it has members — roughly seven passes in eight carry no deep article, and an empty
  labelled block invites the model to comment on its absence.

  **`forex_macro_sentiment` stays on v4**: it runs no deep tier and is the control for that
  experiment, so a v5 there would fork its series for a block that never renders.
- **Bump the version when the prompt changes** — different prompts score the same news differently,
  so the consumer must keep the series apart (replay/backfill). A bump = a new file.

## Prompt metadata & reproducibility (ISSUE_33)

Every prompt is set in stone per version and carries a **YAML front-matter** block the builder parses
into `PromptMetadata` (`types/prompt_metadata.py`) — the `---` block never leaks into the rendered
prompt:

```markdown
---
id: sentiment-crypto
version: 1
author: FiniexRAGEngine
created: 2026-07-09
description: Crypto fear/greed sentiment scoring from retrieved news articles
---
You are a crypto-market sentiment analyst...
```

- `content_hash` is a short SHA-256 of the **template body** (front-matter excluded). A
  behaviour-changing edit moves the hash — a **silent prompt change is visible in the output**; a
  cosmetic metadata fix (author typo) does *not* move it, so the series stays intact.
- The front-matter is optional-tolerant: a template without a `---` block falls back to `id = name`,
  `version =` the requested version, empty author/created/description (no hard fail for legacy prompts).
- The outcome envelope records **`prompt_id` + `prompt_version` + `prompt_hash`** alongside the
  score, so a consumer can tell exactly which prompt produced it. Those fields are filled when the
  envelope is assembled (ISSUE_7); the `eval` CLI already surfaces the identity as
  `prompt <id>@v<version> #<hash>`. Parsed templates are cached (a prompt is immutable per version).

## Structured output

`OpenAIProvider.complete_structured(prompt, json_schema)` (`core/llm/openai_provider.py`) calls
chat-completions with a `response_format` JSON schema, low `temperature` + `timeout` from `LlmConfig`,
and returns an `LlmCompletion(data, usage)`.

- The LLM returns **only the scored fields** — `SentimentLlmOutput`: `signal`, `sentiment_score`,
  `confidence`, `reasoning`, `urgency`. **Provenance (`sources`), `is_breaking` and `symbol` are
  attached by the engine** from the actual retrieved articles; the model never invents article ids.
- `SentimentLlmOutput` is strict (`extra='forbid'`, all fields required), so a malformed completion
  is rejected on validation.

### Model profiles — how a model family is called

`ModelProfiles` (`core/llm/model_profiles.py`) resolves a model id to its family's `ModelProfile`
(longest prefix; dated snapshots and `ft:` fine-tunes resolve to their base family; an unknown
model keeps the behaviour it had before profiles). The provider asks it what to send:

| Family | `temperature` | Schema | Reasoning | Timeout per attempt |
|---|---|---|---|---|
| `gpt-5` (`gpt-5`, `-mini`, `-nano`; shut down by OpenAI 2026-12-11) | omitted — a hard 400 otherwise | **strict** | yes | 120 s |
| `gpt-6` (`-luna`, `.1-terra`, `.2-sol`, the named successors) | omitted — a hard 400 otherwise (observed 2026-12-12) | **strict** | yes | 120 s |
| `gpt-4o` (`gpt-4o`, `-mini`) | sent | hint | no | `llm.timeout_seconds` (30) |
| anything else | sent | hint | no | `llm.timeout_seconds` (30) |

**Strict output** constrains decoding to the schema (`strict: true`, every property required,
`default` removed, `Optional` fields stay nullable, ranges kept). The reasoning family needs it: with
the schema as a hint, gpt-5-mini returned `urgingency` for `urgency` on its first pass (2026-10-11)
and gpt-5-nano dropped `urgency` 12 times in its September trial. The `gpt-4o` row is pinned by a
test — it produces the public live series, and changing how it is called would change those series
without moving any fingerprint, so that is decided like a prompt bump.

**The timeout is a property of the family too.** Reasoning calls take tens of seconds; a 2 s call of
the fast family that hangs should not wait as long. So the reasoning family declares its own
per-attempt ceiling and every other family keeps the global one (ISSUE_128).

The boot log states each model's profile once (`[MODEL] gpt-5-mini · family gpt-5 · reasoning ·
strict output · no temperature · timeout 120 s`), and `models_cli` shows it as a column.

## Model governance (per-pipeline model + allowlist)

The eval model is **series-defining, exactly like the prompt**: a different model yields
different scores for the same news. Its declaration is therefore two-level:

- **Each pipeline declares its model — required.** `"llm": { "model": "gpt-4o-mini" }` in the
  constellation; there is deliberately **no global default model**, so an app-config edit can
  never silently retarget every pipeline's signal series at once.
- **`app_config.llm.allowed_models` is the governance allowlist.** A pipeline requesting a model
  outside it fails at assembly (`ConfigurationError`) — fail fast, before any spend. The list is
  overridable in the gitignored `user_configs` (replaced wholesale), which is also how a
  **fine-tuned model** enters: allowlist its `ft:...` id there, point a pipeline at it, add a
  pricing entry — done. Self-hosted OpenAI-compatible endpoints (vLLM, Ollama) plug in via
  `llm.base_url` (user_configs — private infrastructure).
- **The served model is captured per call.** The configured name (`gpt-4o-mini`) is an *alias*
  the provider retargets silently to dated snapshots; every response reports the actual one
  (`response.model`). It lands in `cost_log.model_snapshot` and the envelope's
  `metadata.model_snapshot` — a silent snapshot switch becomes visible in the series, exactly
  like a `prompt_hash` change (the model-side half of reproducibility, ISSUE_33). Pricing keys
  on the configured alias; the snapshot is the trace.
- **Availability is checked, staged like the run.** `core/llm/model_catalog.py` verifies the
  configured ids against the provider's live list (`models.list`, free) in two sections:
  **ingest** — the embedding model, which is corpus-binding (#16): if it vanishes, ingest *and*
  query embedding fail with no substitute short of re-embedding the corpus — and **llm stage** —
  every `allowed_models` entry. Runs **softly at server boot** (warn, never block; the allowlist
  stays the hard gate) and manually via `models_cli`. With a custom `llm.base_url` the eval
  models are checked against that endpoint while the embedding model stays checked against the
  OpenAI default. The embed call also captures the served model (`response.model`) into
  `cost_log.model_snapshot` — embedding ids carry no alias/snapshot pair (the id *is* the
  version), but if one were ever retargeted the alias-drift warning would fire for ingest too.
- **The provider is a seam.** The eval flow depends only on `AbstractLLMProvider`;
  `llm.provider` names the implementation, resolved by `core/llm/provider_factory.py` (the
  `source_factory` mirror — an unknown name fails at assembly). A genuinely different API
  protocol = a new provider class + factory entry; OpenAI-compatible endpoints (vLLM, Ollama,
  fine-tunes) are **not** one — they ride the existing class via `base_url` / the model string.

## Multi-model variant fan-out (ISSUE_42)

One constellation can evaluate through **several models in parallel** — double-tracking for
model comparison and for feeding multiple consumers. The `llm` block takes a `models` list
instead of `model` (exactly one form; the single form stays the default):

```json
"llm": {
    "models": [
        { "name": "gpt-4o-mini", "sub_pipeline_id": "mini",        "default": true },
        { "name": "gpt-4o",      "sub_pipeline_id": "4o_enhanced" }
    ]
}
```

- **Registry-level expansion, format A** (confirmed with the Testing IDE): the registry fans
  the constellation into one *logical pipeline per variant* — the `default` variant keeps the
  bare `pipeline_id` (archived series continue seamlessly), the others get
  `<pipeline_id>_<sub_pipeline_id>` (charset `[a-z0-9_]`, collision-guarded at load).
- **A variant stream is an ordinary `pipeline_id`.** Downstream needs zero fan-out awareness:
  the assembler builds each stream like any pipeline (allowlist gate per variant model), the
  CLIs/API address streams by id (`--pipeline crypto_sentiment_4o_enhanced`, launch entry
  "Evaluate Symbol @ variant"), cost/perf rows and the outcome store split per stream, and
  the model check lists every variant model with its stream under 'used by' — all for free.
- **Grouping hints in the envelope** (`metadata.variant_group` / `variant`, additive): every
  variant of a fanned constellation carries both — `variant_group` equals the default
  stream's id ("derivative of *that* series"), so `pipeline_id == variant_group` ⇔ the
  default variant. Single-model pipelines **omit the keys entirely** (absent = the pre-fan
  JSON, no `schema_version` bump). Consumers group fan streams by these instead of parsing ids.
- **The comparison is anchored:** identical prompt fingerprint (ISSUE_33) + shared corpus and
  retrieval, different model — any score difference is attributable to the model
  (`sub_pipeline_id` deliberately decouples the stream name from the model behind it, which
  can be swapped/pinned per ISSUE_40 without renaming the series).
- **Costs:** N× the LLM calls (the intended spend), 1× corpus — the ingest pass is idempotent,
  so the non-default streams re-run it for cents (fully single-run once the ingest worker
  ISSUE_10 lands). Running a stream = one `run` call per stream id; the eval worker will
  iterate all logical pipelines.
- **Toggle a variant with `enabled`:** each variant carries `enabled` (default `true`); an
  `enabled: false` variant stays *defined* but is skipped at expansion — no stream, no cost —
  so you toggle the expensive `4o` double-track instead of deleting it (the default variant
  can't be disabled; it owns the bare id). It is togglable **per gitignored override without
  restating the array**: pipeline overrides merge the `models` list **by `sub_pipeline_id`**
  (`sources` merge by `source_id`), so a one-line override
  `"llm": { "models": [ { "sub_pipeline_id": "4o_enhanced", "enabled": false } ] }` flips just
  that flag and inherits the rest — see `configs/pipelines/` + `user_configs/pipelines/`.

## Errors & cost

Failures map to the taxonomy: timeout → `LLMTimeoutError` (LLM_TIMEOUT), backend error →
`LLMApiError` (LLM_API_ERROR), non-JSON output → `LLMParseError` (LLM_PARSE_ERROR) — all rooted at
`LLMError`. Token `usage` is captured on every call and, when a `CostRecorder` is set, logged under
`section='llm_eval'` (ISSUE_23) — the LLM eval is where real spend appears. The call's `duration_ms`
rides the same row (ISSUE_32), so the cost log doubles as the API-latency log (`perf_cli`). The
usage is recorded **before** the payload is parsed: a completion that is not JSON was still billed.

**Retries are ours, and every attempt is a row (ISSUE_128).** The OpenAI SDK retries on its own —
2 retries by default — and nothing used to set `max_retries`, so a "90 s" timeout was ~271 s, the
answering attempt's `duration_ms` held the hidden ones, an attempt that timed out left no trace, and
a quota 429 was retried twice before the breaker saw it. Now every OpenAI client is built with
`max_retries=0` and `core/llm/openai_call_runner.py` runs the loop — for the evaluation call, the
price probe, and ingest and query embeddings alike:

- **The SDK's policy, mirrored** (openai 3.3.1): retry timeouts, connection errors, 408/409/429 and
  5xx; obey `x-should-retry`; wait `retry-after-ms` / `retry-after` up to 120 s, otherwise
  `min(0.5 · 2ⁿ, 8 s)` with 0.75–1.0 jitter. **Never retried:** an exhausted quota (straight to the
  breaker), any other 4xx, an error without a status.
- **A pass deadline, not only a count.** `run_pass` binds the pass deadline into the context it
  hands the thread; no retry starts with less than 5 s left after its backoff, and every attempt's
  timeout shrinks to what the pass still has.
- **One `cost_log` row per attempt** with `attempt` (1-based) and `outcome` (`ok` · `timeout` ·
  `connection` · `rate_limited` · `server_error` · `rejected` · `quota`). A failed attempt's tokens
  and USD are **NULL** — whether it was billed is unknown, and a plausible 0 would hide exactly that.
  Embeddings write one row per batch request, so a batch that answered is kept when a later one fails.
- **One WARNING per retry**, and one for the final failure once a retry has happened:
  `[LLM] <pipeline> · gpt-5 · attempt 1/3 timeout after 120.0 s — retrying in 0.9 s`.
- `llm.max_retries` / `embedding.max_retries` (default 2) are operational and outside the
  fingerprint. The envelope is unchanged: a consumer would not act differently on a retry.

**Cost circuit-breaker (ISSUE_47).** The provider is the authoritative spend ceiling — OpenAI returns
429 `insufficient_quota` at the account limit — so a shared `BudgetGuard` *reacts* to that signal
rather than re-estimating spend. A quota error at any paid seam (embeddings *or* LLM) routes to
`BudgetExceededError` on its first attempt (a plain `rate_limit_exceeded` is retried, then stays the
LLM_API_ERROR path); the
guard suspends paid work and `should_attempt()` gates every subsequent paid call, so the engine backs
off instead of hammering a limited account. A suspended eval degrades to a clean HOLD
(`BUDGET_EXCEEDED`, `basis='degraded'`, `status='partial'`); a suspended ingest pass logs
`suspended (quota)` (stored 0). After `reprobe_interval_seconds` one probe is allowed and the first
success auto-resumes. State shows on `/health` (`budget` block); config is `cost.circuit_breaker`
(`enabled`, `reprobe_interval_seconds`, optional warn-only `soft_daily_usd`).

Wiring this stage into `Pipeline.run` (retrieve → build → complete → assemble envelope) is **ISSUE_7**.
