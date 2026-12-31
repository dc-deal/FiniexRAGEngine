# FiniexRAGEngine

[![tests](https://github.com/dc-deal/FiniexRAGEngine/actions/workflows/tests.yml/badge.svg)](https://github.com/dc-deal/FiniexRAGEngine/actions/workflows/tests.yml)

**A configurable RAG engine that turns unstructured sources into typed trading signals.**

> **Status:** Alpha · `v0.3.6-alpha` · a **live-capable, cost-safe signal producer** —
> background ingest/eval workers on independent cadences over one shared corpus
> (`--workers`), a hard budget circuit-breaker, an output-consistency guard, and a weekly
> Telegram report make an *unattended* run safe. `GET /latest` serves the persisted outcome
> instantly and never spends. v0.3.4 widened what the engine reads and what it hands on:
> sets that are only collected, curated e-mail newsletters as a source, retrieval sections
> with their own budgets, weekly signal packages for a consumer, every LLM attempt recorded,
> and a daily briefing that matches the newsletters' stories to the feeds and to the
> engine's own reactions. v0.3.5 finishes the briefing (light and dark, bold key phrases,
> rule-bound images, one copy per recipient) and moves every default off the `gpt-5` models
> OpenAI shut down on 2026-12-11, to their named `gpt-6` successors. v0.3.6 gives the briefing
> its writers: a mascot correspondent, a second one beside it with field reports and an editorial
> of two, and a Saturday edition in which both talk the week's top news through.

FiniexRAGEngine fetches unstructured external content (news feeds, blogs, and later
event/socket streams), retrieves the relevant subset via a vector store, and asks a large
language model to distill it into a **typed, structured signal** — on a schedule. Each
configured *pipeline* declares its inputs and the signal it produces; the engine runs them
in the background and serves the latest result over a small HTTP API.

The first pipeline turns crypto news into a per-symbol **fear/greed sentiment** signal.

> 📋 **[Vision & Roadmap](https://github.com/dc-deal/FiniexRAGEngine/issues/1)** (issue #1) —
> the full vision, the phased plan, and where the build currently stands.
> 📖 **[Documentation](docs/index.md)** — architecture overview, per-stage flow maps, and
> the development/operations guides.

---

## Why a pipeline engine (not a one-off script)

The hard part of a news→signal system is the **retrieval squeeze**: there are far more
articles than fit into a prompt, they repeat across feeds, and only the recent, relevant
ones matter. FiniexRAGEngine treats this as a declarative dataflow:

```
Trigger (timeframe bar-close · breaking-wake · event-socket planned)
  └─ Pipeline (declared as a "constellation" JSON)
       ├─ Sources[]   RSS · blog · socket · API   (pluggable connectors)
       ├─ Scope       market + symbols
       ├─ RAG stage   ingest → normalise → embed → store → retrieve (top-k, recent, deduped)
       ├─ Analysis    prompt + LLM (structured output)
       └─ Outcome     typed signal (sentiment, trend, events, …)
  → persist outcome to the store
```

Adding a new signal type = adding a constellation JSON + an outcome model. The HTTP
contract and the engine stay the same.

---

## Architecture at a glance

| Layer | Responsibility | Default backend |
|---|---|---|
| Sources | fetch raw articles | RSS (feedparser) |
| Vector store | growing, deduped article corpus + similarity search | PostgreSQL + pgvector |
| Embedder | text → vector | OpenAI embeddings (local model swappable) |
| LLM provider | structured analysis | OpenAI chat-completions |
| Outcome store | source of truth for every produced signal | pgvector / JSONL |
| API | health, pipeline listing, run, latest | FastAPI |

All cross-cutting choices (vector store, embedder, LLM) sit behind small interfaces, so a
backend can be swapped without touching the pipeline logic.

The response is a **generic envelope + per-pipeline payload** — every consumer parses the
same shell regardless of the signal type:

```json
{
  "schema_version": "2.0",
  "seq": 1042,
  "stream_epoch": 1,
  "pipeline_id": "crypto_sentiment",
  "outcome_type": "sentiment_fear_greed",
  "data_origin": "live",
  "instance_id": "a1b2c3d4e5f6",
  "config_fingerprint": "904c2e16bbfb",
  "prompt_version": "1",
  "prompt_id": "sentiment-crypto",
  "prompt_hash": "1f191112898f",
  "trigger_reason": "scheduled",
  "timestamp": "2026-06-28T11:00:00Z",
  "available_msc": 1787133785489,
  "status": "success",
  "result": [ { "symbol": "BTCUSD", "signal": "HOLD", "sentiment_score": 0.45, "confidence": 0.78, "reasoning": "...", "basis": "llm", "evidence_as_of": 1787133205000, "base_currency": "BTC", "quote_currency": "USD", "sources": [ ... ] } ],
  "metadata": { "model": "gpt-4o-mini", "articles_relevant": 23, "processing_time_ms": 1823, "cost_usd": 0.0029, "stage_timings": [ ... ] },
  "errors": []
}
```

---

## Quickstart

```bash
cp .env.example .env                # then set OPENAI_API_KEY and FINIEX_API_TOKENS
docker compose up -d                # pgvector PostgreSQL + pgAdmin + the engine container

docker compose exec ragengine bash  # enter the container, then build the schema:
python -m finiexragengine.cli.migrate_cli          # applies migrations/ (re-run = no-op)

# The server refuses to start without a consumer token (#98) — deliberate, so an
# unauthenticated engine can never be what a forgotten variable produces.
python -m finiexragengine.cli.server_cli --reload --port 8100

# live mode: + background ingest/eval workers on their own cadences (continuous,
# PAID OpenAI activity — deliberate opt-in)
python -m finiexragengine.cli.server_cli --workers --port 8100

# + a live terminal dashboard (needs a TTY; console logs move to the file log)
python -m finiexragengine.cli.server_cli --workers --live --port 8100
```

**Unattended, the engine runs as a service without the dashboard** — a console it shares is a
console that can suspend it, and on 2026-09-20 a host reset cost 12 h 50 m because nothing
restarted a hand-started window. Parameters for NSSM and systemd, the stop semantics and the exit
codes: [`docs/development/running_as_a_service.md`](docs/development/running_as_a_service.md).

The `--live` dashboard while the engine runs — one row per worker (source-set and pipeline),
stage state on top, a colour-coded activity stream below:

![Live terminal dashboard: per-worker SOURCES / INGEST / RETRIEVAL / LLM rows, engine-wide BUDGET and BREAKING, and a scrolling activity stream](docs/assets/live_display.png)

```bash
# /health is the one route reachable without a token (an uptime probe needs it):
curl localhost:8100/v1/health

# everything else takes a bearer token — the one you set in .env (#98):
curl -H "Authorization: Bearer $TOKEN" localhost:8100/v1/pipelines
curl -H "Authorization: Bearer $TOKEN" localhost:8100/v1/pipelines/crypto_sentiment/latest

# POST /run spends money on request and is NOT registered by default. Turn it on
# deliberately (`api.run_endpoint_enabled`) for development, or use `run_cli`:
python -m finiexragengine.cli.run_cli --pipeline crypto_sentiment
```

The server binds `127.0.0.1` by default and is reached through a TLS-terminating reverse proxy in
deployment — it never speaks to the internet directly. See
[connect_contract.md](docs/architecture/connect_contract.md) for the scheme, the token's lifetime
and the rotation procedure.

Run the tests:

```bash
pytest tests/ -v     # free suite (live API tests are excluded by default)
pytest -m paid -v    # live tests against the real OpenAI API — fractions of a cent
```

CI runs the free suite on every pull request and merge (see `.github/workflows/tests.yml`).

### Your own daily briefing

Point the engine at a mailbox that receives the newsletters you read, and it sends you a short issue every
morning. Each newsletter story is matched to the feeds the engine ingests and to its own reactions, so the issue
says what happened and also whether the engine had the story first and whether a stream flagged it. The alarms
no newsletter carried get a section of their own. Optionally each story gets one bold key phrase and a small image
by fixed rules — a portrait, a product's or the company's logo, or a symbol from Wikimedia Commons, two of them as
a split tile, never a decorative picture — in light and dark. It can be written by a mascot: a byline with its
round portrait for the day's mood, a short lead and, beside it, a second correspondent — a short field report on
some days, an editorial of two and a name on every story. Ours are Pip and Pipette, the park's mascots (pictures and
character cards in a repository of their own, cloned into `assets/mascot/`, open at `/v1/mascot` for every
surface); a clone of this repository has Dot and Dash, a small example set drawn by program
(`assets/example_mascot/`, MIT), and a set of your own uses the same format. On Saturdays an edition of its own
looks back on the week: its top news talked through by both correspondents, a topic at a time, and a short
exchange off the record at the end. An issue leaves out what a recent one already showed, and public holidays are
days off. It works with the two public pipelines, costs about a cent per issue, and is set up in eight steps: **[the briefing quickstart](docs/guides/briefing_quickstart.md)**.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/briefing_example_dark.png">
    <img src="docs/assets/briefing_example_light.png" width="600"
         alt="An example issue of the Finiex Briefing with invented stories: Pip and Pipette in the byline, Pipette's field report from New York, three top stories each marked with its correspondent, and the editorial of two signed by both">
  </picture>
</p>
<p align="center"><sub>An issue with invented stories, drawn with the engine's own renderer
(<code>python -m scripts.docs.readme_briefing</code>). The pictures of Pip and Pipette are not under the MIT
License — see <a href="TRADEMARKS.md">TRADEMARKS.md</a>.</sub></p>

---

## Configuration

- `configs/app_config.json` — service-wide defaults (API, LLM model, embeddings, vector store,
  telegram + weekly report).
- `configs/pipelines/*.json` — one file per pipeline ("constellation"): sources, symbols,
  retrieval parameters, trigger, and the breaking-news threshold.

Both are validated into typed Pydantic models on load. Every level has a gitignored
**user override** (`user_configs/app_config.json`, `user_configs/pipelines/*.json`,
`user_configs/source_sets/*.json`) deep-merged onto the tracked file — machine-specific
values (secrets, a dev symbol subset, a feed switched off on this egress IP) without
touching committed config. Applied uniformly on every surface: all loading goes through
`AppConfigManager` (its constructor for the app config, its `build_*_registry()`
factories for constellations and source-sets). On startup, every applied override is
reported once as a one-liner (`[OVERRIDE] pipelines/crypto_sentiment.json ·
floor_distance 0.7→0.65 · symbols 8→2`), with typo'd keys flagged (`⚠ key?`) — a
forgotten override never steers a run silently (`logging.warn_on_override`, default on).
Between the two sits an optional **private layer**, `configs_private/` — a separate repository for
pipelines, source sets and prompts an operator does not publish; this repository ships the engine
and a complete reference configuration, and loads a private layer when one is checked out.
Full guide — the three layers, merge semantics, load paths, report format:
[docs/development/user_configs_overrides.md](docs/development/user_configs_overrides.md).

The **database schema is not configuration** — it is owned by the numbered SQL files in
`migrations/` and applied with the migrate CLI, so it can evolve on a populated database
without data loss. The engine refuses to start against a schema that is behind the repo.
See [docs/development/migrations.md](docs/development/migrations.md).

---

## Remote operation — what can be answered without a session on the host

The engine runs unattended on a server; the people and tools that need to ask it questions are
somewhere else. So the diagnostics are **routes, not a shell**: everything an operator or a
collector needs is a read over HTTPS, and nothing that answers can change the engine or spend money.

| Route | Grant | Answers |
|---|---|---|
| `GET /v1/health` | *open* | alive, worker cadences and last runs, journal + deployment identity, budget, stall state |
| `GET /v1/build` | *open* | version, commit, whether the tree was dirty, process start, interpreter version — **which code is actually running, on what** |
| `GET /v1/pipelines` | `pipelines:<id>` | the constellations a token may see: symbols, trigger, cadence |
| `GET /v1/pipelines/{id}/latest` | `pipelines:<id>` | the newest persisted envelope, served from the store |
| `GET /v1/pipelines/{id}/envelopes` | `pipelines:<id>` | a bounded range of the series (`?since=`, `?epoch=`) |
| `GET /v1/pipelines/{id}/archive` · `/archive/days` | `pipelines:<id>` | the series in a **UTC** window (`?from=`, `?to=`, ≤ 24 h, ≤ 500 lines) as NDJSON in the export's line shape — beyond the replay window, today included; plus lines per day |
| `GET /v1/stream/{id}` | `pipelines:<id>` | the same series live, as SSE |
| `GET /v1/packages` · `/{id}` · `/{id}/zip` · `POST /{id}/receipt` | `packages:<id>` · `receipts:<id>` | **signal packages**: closed UTC days of every pipeline, zipped weekly, chained, fetched with `Range` and confirmed by a receipt that needs the hash and a complete download — the collector's tick-package contract ([signal_packages.md](docs/architecture/signal_packages.md)); health and schedule are open |
| `GET /v1/reports` · `/{name}` | `reports:<name>` | the engine's own metrics surfaces as JSON — health, quarantine history, latency, the breaking funnel |
| `GET /v1/diagnose/{name}` | `diagnose:<name>` | `feed`: one configured feed fetched and parsed from where the engine runs · `memory`: what the process holds — GC pauses, top object types, live counts, tracemalloc growth when enabled |
| `GET /v1/logs/{name}` | `logs:<name>` | the engine's log over a **UTC** time range, redacted |
| `GET /v1/configs` · `/{name}` | `configs:<name>` | the **effective** configuration this process runs, `user_configs/` overlay included, credentials masked |

The last two exist because of one incident. On 2026-09-08 four host-connectivity outages had their
cause in a single word inside a traceback (`getaddrinfo failed`), and reading it required RDP while
the incident was still running. The reports could say every feed had failed at once; only the log
could say why — and only the configuration could say what the machine was actually running while it
happened.

### What keeps this safe

- **Read-only by construction.** `POST /v1/pipelines/{id}/run` is the one route that turns a request
  into provider spend, and it is **not registered in production**
  (`api.run_endpoint_enabled`, default off). There is no write route and no database exposure.
- **TLS at the edge, loopback behind it.** The server binds `127.0.0.1`; a reverse proxy terminates
  HTTPS. The engine never speaks to the internet directly.
- **Access is granted by name, never by omission.** Every consumer token declares `grants` —
  `<surface>:<name>`, and the field is *mandatory*: a token without it fails at boot rather than
  defaulting to everything. A surface added later is unreachable until someone writes its name into
  a token, which is why `logs` and `configs` reach nobody by default. The surface half is bound to
  the route by FastAPI's own `SecurityScopes`, and a test walks every registered route to assert a
  token holding nothing is refused — the declaration is checked, not trusted.
- **A listing never advertises what it would refuse.** `/v1/reports` and `/v1/configs` return only
  what the caller may fetch, so a scope cannot be mapped by probing.
- **Credentials cannot ride out on a payload.** Two layers, and the second is the guard: log lines
  and config values pass a shared pattern scrubber (`finiex_auth.redaction`, shared with the Testing IDE — DSNs, bearer tokens,
  `sk-…` keys, Telegram bot tokens, API keys in a feed URL's query string), and every *string* a
  config model can publish is classified by hand as public or secret. A contract test walks the
  models and fails the build when a field is added that nobody classified — an unclassified string
  is masked at runtime until someone decides. The two credentials that matter most are not in the
  config at all: `DATABASE_URL` and `OPENAI_API_KEY` are environment variables.
- **An altered answer says so.** The log route reports `redacted_lines`; the config route names
  every masked path. A withheld value is honest; a silently changed one is not.
- **Rate limits** on the open route (60/min) and on failed authentication (10/min), per client.
- **Tokens are revocable individually** and carry a `note` saying who holds them; `active: false` is
  a kill switch that does not require deleting the entry.

The full contract — the scheme, token lifetime and rotation, and what each route may claim — is
[docs/architecture/connect_contract.md](docs/architecture/connect_contract.md); the question-indexed
runbook is [docs/development/diagnostics.md](docs/development/diagnostics.md).

---

## Inspecting the vector store (pgAdmin)

The dev stack ships a browser database admin at **http://localhost:5050** (pgAdmin,
started by `docker compose up -d`). Log in with `admin@local.dev` / `admin`; the
**FiniexRAGEngine** server is pre-registered — enter the database password `ragengine`
on first connect. You can then browse the `articles` corpus and run the pgvector
similarity queries by hand — see
[docs/development/database_inspection.md](docs/development/database_inspection.md).

**CLI tools.** Run one **full pipeline pass** (`run_cli.py` — the console twin of `POST /run`),
grow the corpus with one **ingest pass** (`ingest_cli.py` — fetch → embed → upsert, idempotent),
preview a single symbol's **evaluation** (`eval_cli.py` — signal + rendered prompt excerpt), check
per-symbol corpus **coverage** (`coverage_cli.py`), and read the **cost** and **performance**
reports (`cost_cli.py` / `perf_cli.py` — token/USD spend and API latency by section). Check **feed
health** (`sources_cli.py` — poll reliability, flag/quarantine, recent problems, orphan notice) and
diagnose a failing feed's raw output (`feed_doctor_cli.py`). When a deploy moves the scores, ask
whether the **evidence** moved with them (`retrieval_drift_cli.py` — the retrieval funnel per
pipeline, config fingerprint and weekday, so a weekend is never read as a release).
Read the **weekly report** in the
console (`report_cli.py`) and **export** produced signals to the rotated JSONL archive
(`export_cli.py` — closed UTC days only, idempotent, for handover/backfill). Every paid pass ends
with a `--- run metrics ---` footer, so spend is never silent. All entries are in `.vscode/launch.json`;
details in the [DB inspection doc](docs/development/database_inspection.md#coverage-report-cli).

---

## Status

In active development — a live-capable, cost-safe signal producer. Implemented and tested
today, most load-bearing first:

- **Two-worker live service (#10, #16)**: acquisition and evaluation run as
  independently-clocked background workers over one shared corpus — ingest per
  **source-set** (declared once, referenced by N pipelines; fast and LLM-free, because RSS
  windows slide), eval per signal stream (fan-out variants included), each firing on a
  **bar-close timeframe grid** (M1…D1 — deterministic, restart-independent trigger times that
  pair with the consumer's bars; cadence stays decoupled from the retrieval lookback). Opt-in via
  `--workers`; every pass logs its own spend, worker states surface in `/health`. The corpus
  is **stamped with its embedding model** in the database and refuses to boot on a mismatch —
  mixed vector spaces are impossible.
- **Pipeline orchestration & a strict output contract (#7)**: a pass executes the real
  staged flow — ingest → per-symbol eval → envelope assembly — honoring the contract on
  every response: **every symbol always present**, `partial` preferred over `error`,
  taxonomy-typed `RunError`s, and *always a parseable envelope* (the API answers `200` +
  `status: 'error'` on internal failure, never a bare 500). A downstream collector can parse
  every response.
- **Cost circuit-breaker (#47)**: the top risk of an unattended paid run, handled. The engine
  reacts to the provider's own spend limit — an OpenAI `insufficient_quota` at any paid seam
  **suspends paid work**, backs off, and **re-probes** on a cool-off (auto-resume); a
  suspended eval degrades to a clean `BUDGET_EXCEEDED` HOLD, a suspended ingest logs
  `suspended (quota)`, and the state shows on `/health` — no dollar-accounting to drift out
  of sync with the provider.
- **Breaking detection (#11)**: the flash-crash path. **Near-continuous ingest** (conditional
  GET, so fast polling stays cheap + polite) feeds an **LLM-free** cluster-burst + keyword
  detector that flags candidates on the corpus; a flag **wakes the eval worker out-of-band**
  (jumps the interval) at each pipeline's own sensitivity, the LLM **confirms**
  (`urgency ≥ threshold`), and a **reaction-time report** (engine vs end-to-end, from the
  store) shows the flagged→confirmed funnel. Consecutive confirmations are grouped into one
  **episode** by a Schmitt trigger (open high, hold low) rather than a bare gap — the LLM's
  urgency is quantised, so a threshold-sized wobble used to split one story into five (#82);
  a **state timeline** (`--timeline`) shows the flips next to the episodes, and episodes are
  clustered lexically into **stories** (TF-IDF over the reasons, #96), so *"N episodes over M
  stories"* is a measurement rather than a hand count. The live stream is the next slice (#9) — it
  carries the **full cadence**, not a breaking-only push: `is_breaking` is a field, not a channel.
  See [breaking_detection.md](docs/architecture/breaking_detection.md).
- **Honest retrieval — the "squeeze" (#5, #24)**: two-tier top-k with a recency window,
  symbol-aware query expansion, semantic dedup before the token cap, and a min-similarity
  floor — a symbol with only off-topic coverage degrades to a clean, zero-cost `no_data`
  HOLD instead of a signal hallucinated from generic news. A per-symbol **retrieval funnel**
  in every envelope explains how each context was built. See
  [retrieval_policy.md](docs/architecture/retrieval_policy.md).
- **LLM analysis with governed, reproducible series (#6, #33, #40)**: versioned Jinja2
  prompt templates + structured OpenAI output → typed, validated per-symbol sentiment. Every
  envelope carries the prompt **content-hash fingerprint**; each pipeline declares its eval
  model behind an `allowed_models` gate, and the **served snapshot** (`response.model`) is
  recorded per call — a silent alias retarget is detected, so a signal series stays
  attributable to the exact model *and* prompt that produced it. See
  [prompt_and_llm_stage.md](docs/architecture/prompt_and_llm_stage.md).
- **Symbol model & query consolidation (#70)**: each symbol declares its `base`/`quote` legs
  (emitted as `base_currency`/`quote_currency`, validated `key == base + quote`) plus its retrieval
  query. Symbols sharing a query — e.g. `ETHUSD`/`ETHEUR`, one asset in two quote currencies — are
  analysed **once** and fanned to each label: the labels agree by construction and the LLM is not
  paid twice for the same news, while distinct-query pairs (any FX pair) stay independent. See
  [symbol_model_and_grouping.md](docs/architecture/symbol_model_and_grouping.md).
- **Output consistency guard (#35)**: schema-valid but internally contradictory LLM rows (a
  `BUY` scored negative, a near-certain `HOLD`, an empty reasoning) are caught by a
  deterministic, zero-cost post-check and degraded to a clean `HOLD` (`partial` run, raw
  output kept) — a confidently-wrong signal never leaves the engine unmarked, and it can
  never trigger a breaking push.
- **Cost & performance, captured at the call (#23, #32, #128)**: one billing-log row per API
  call attempt (exact tokens + USD, frozen from the price table at record time) *and* its latency —
  retries are run by the engine, not hidden in the SDK, so a timed-out attempt is a row too, with
  its spend recorded as unknown; a shared stage timer; `cost` + `perf` CLIs with per-section
  avg/p95/max and an attempts block (retried calls, failures by outcome); every spending pass
  ends with a `--- run metrics ---` footer. The store is the metrics warehouse — reports read
  from it, they are not a separate telemetry system.
- **Weekly report & Telegram alert surface (#27)**: one typed `WeeklyReport` model — cost,
  latency, source health, **no-data/coverage** (per-symbol no-data share vs the retrieval
  floor, with a calibration-candidate flag), breaking funnel, storage, and **store-derived
  worker liveness** (a silent stream reads `STALE`, no heartbeat needed) — rendered by two
  surfaces from the same numbers: the console (`report_cli`) and a **Telegram bot** (weekly
  cron + on-demand `/report`). Pure store reads, no paid calls; credentials live only in
  `user_configs/`. Each weekly run also **incrementally auto-exports** the closed-day JSONL
  archive — a DB flag tracks handed-over days, so only newly-closed days are written
  (default on; `--no-export` skips). See [weekly_report_and_alerts.md](docs/architecture/weekly_report_and_alerts.md).
- **Outcome store & cached serving (#8, #36)**: every produced envelope is persisted
  (Postgres — the source of truth for replay and error statistics) with the **raw LLM output**
  next to it, so a run is fully reconstructable: raw output ↔ normalized result ↔ prompt
  fingerprint. `GET /latest` is an indexed read — instant, zero spend.
- **Source health & rotating logs (#11, #49)**: every poll is recorded per feed; status-aware
  fetch classifies failures (a fast loop's HTTP 429 is `RATE_LIMITED`, not a fake parse
  error), and a persistently failing feed is **flagged + quarantined** so the loop backs off.
  A **Sources report** and a **feed doctor** make a bad feed one command away; a **daily
  rotating file** log means an overnight run survives the scrollback. See
  [source_health_and_logging.md](docs/architecture/source_health_and_logging.md).
- **Survives a dead feed (#73, #75)**: every fetch carries a **deadline** (10s default,
  per-source override). Without one, a host that accepts the connection and then goes silent
  blocks its worker *forever* — `feedparser` passes no timeout, so the socket inherits "wait
  indefinitely". With one, the hang becomes an ordinary failure and the quarantine above handles
  it. Because error handling only covers *failing*, never *never returning*, a **stall watchdog**
  backs it up: no completed pass within `max(3 × cadence, 15 min)` and the worker is named in the
  log, on `/health`, in Telegram, and in red on the live dashboard.
- **Independent workers (#74)**: a hung pass stops **one** worker, not the engine. The workers no
  longer share a lock — cost is attributed per pass instead of by a session delta, so
  `metadata.cost_usd` stays exact without serialization — and each pass carries a wall-clock
  deadline so a worker recovers on its next tick rather than staying dead until a restart.
- **Measures its own feeds (#76)**: every poll attempt is journaled with the time it took —
  **including the ones that failed**, which is the half that used to be missing: a stage that
  raises leaves no timing behind, so timed-out fetches were invisible. Keeping success and failure
  latency apart answers the question that mattered when a central-bank feed went quiet mid-run —
  a failure that burned the full deadline is a **slow** feed (raise it), one that returns in
  milliseconds is a **dead** one (do not bother). Outages are read as gaps in a feed's poll series
  against its own cadence, so the price of a 24-hour quarantine is stated in polls not made. See
  [diagnostics.md](docs/development/diagnostics.md) — a runbook indexed by question, not subsystem.
- **Survives a bad article too (#79)**: article text is fitted to the embedding model's token
  limit before it is sent (exact counting, trimmed on a token boundary, and the trim recorded per
  article next to the untouched original) — and if the provider rejects an input anyway, the batch
  is bisected so that item costs only itself instead of the whole ingest pass. Found in production:
  one over-long article had been failing a pass every five minutes for 30 hours, silently.
- **Newsletters as a reference, and a daily briefing (#137, #138, #140)**: curated e-mail newsletters
  arrive through a read-only mailbox with a sender gate and become stories with their own embeddings, in a set
  no pipeline reads. Each story is matched to the feed articles that carried it and to the envelope rows that
  cited them — when the corpus had the story, and whether the engine flagged it — with the match threshold
  calibrated by a blind judged sample. A daily e-mail briefing is built on top: stories chosen by rule, one
  writing call, every measured figure added by the renderer, an issue that always goes out.
  See the [briefing quickstart](docs/guides/briefing_quickstart.md).
- **The briefing finished, and the models moved on (#142, v0.3.5)**: the issue in light and dark (or fixed dark), a
  hairline between stories, one copy per recipient, one bold key phrase per story and a small image by fixed
  rules — a portrait, a product's or the company's logo, a coin or a flag, two as a split tile — from Wikidata and
  Wikimedia Commons, cached and baked so a client's dark mode cannot darken it. OpenAI shut the `gpt-5` models
  down on 2026-12-11: every default now names its `gpt-6` successor, and extracts that gave up during an outage can
  be reopened.
- **Two correspondents and a weekly edition (#145, v0.3.6)**: the briefing can be written by a mascot — a byline
  with a round portrait for the day's mood, a signature, days off, and no story a recent issue already showed — and
  by a second correspondent beside it: a short field report on some days, an editorial of two every day, a name on
  every story, and pictures chosen by code for the place and the scene. On Saturdays an edition of its own looks
  back on the week: each topic opens with its report and its picture, both talk it through, what became of it is
  told from later feed articles, and the second correspondent adds a short web note in which every sentence stands
  on a returned citation, its searches priced per call. The mascot set lives in a repository of its own, is counted
  at boot against the hashes it was cut with and is served at `/v1/mascot`; kept issues are readable remotely
  behind a grant.
- **Foundation — corpus & embeddings (#2, #3, #4, #14, #19)**: RSS ingest into an idempotent,
  shared **pgvector** corpus (store everything, filter at retrieval); OpenAI embeddings
  (`text-embedding-3-small`, 1536 dims) with a query-vector cache; versioned **schema
  migrations** so a populated database evolves without drop-and-recreate.

Next up: **v0.4, the self-tuning engine** — thresholds the engine sets from what it observes (#55, #68),
configuration applied to a running engine (#115), and a profile of what each stream actually said (#132). See the
full **[Vision & Roadmap](https://github.com/dc-deal/FiniexRAGEngine/issues/1)** (issue #1).

---

## Tech stack

Python 3.14 (≥ 3.14.5) · FastAPI · Pydantic · PostgreSQL + pgvector · OpenAI API · feedparser · pytest · Docker

## Development

The codebase is built AI-assisted, pair-programming with [Claude Code](https://claude.com/claude-code)
(Anthropic Opus and Fable models). Architecture, design decisions, and code review stay human —
every change is reviewed and committed manually.

## License

MIT — see [LICENSE](LICENSE). The code only: the Finiex™ names and marks — FiniexRAGEngine, Finiex Briefing, the
wordmark and the signet — and the mascots Pip and Pipette are not covered; see [TRADEMARKS.md](TRADEMARKS.md). The
mascots live in a repository of their own and are served at `/v1/mascot` with their terms (`LICENSE.md`).
