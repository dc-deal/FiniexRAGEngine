# FiniexRAGEngine — Documentation

The engineering docs for the engine. Start with the architecture overview, then follow the
per-stage flow maps; the development docs cover running and operating it.

New here? Read in this order: **Architecture overview → the two flow maps → the stage docs
you need.**

## Guides

- [Your own daily briefing](guides/briefing_quickstart.md) — from a newsletter mailbox to the first issue, in
  eight steps, with files to copy in [guides/examples/](guides/examples/).

## Architecture

- [Pipeline engine architecture](architecture/pipeline_engine_architecture.md) — how the
  engine is structured: the constellation model, the stage seams, the envelope contract.
- **Application flow** (the per-unit maps of each half of the run):
  - [01 · Ingest & retrieval](architecture/application_flow/01_ingest_and_retrieval.md) —
    fetch → embed → store → retrieve.
  - [02 · Analysis & outcome](architecture/application_flow/02_analysis_and_outcome.md) —
    prompt → LLM → guard → envelope → store.

### Stage & subsystem references

- [Retrieval policy](architecture/retrieval_policy.md) — the "squeeze": two-tier top-k,
  recency, dedup, the min-similarity floor and the retrieval funnel.
- [Prompt & LLM stage](architecture/prompt_and_llm_stage.md) — versioned prompts, structured
  output, model governance and served-snapshot capture.
- [Breaking detection](architecture/breaking_detection.md) — the LLM-free flag → priority
  eval → confirmed-push path.
- [Source health & logging](architecture/source_health_and_logging.md) — per-feed poll
  tracking, flag/quarantine, rotating file logs.
- [Weekly report & alerts](architecture/weekly_report_and_alerts.md) — the typed weekly
  model, the console + Telegram renderers, the scheduler and `/report`.
- [Signal stream contract](architecture/signal_stream_contract.md) — the LIVE half of the
  output contract: the frame format, the five `control` codes, the heartbeat, the
  subscribe race, and the range endpoint a collector catches up with (ISSUE_9).
- [Output archive layout](architecture/output_archive_layout.md) — the rotated JSONL
  bucket naming shared with the collector (#9) and the Testing IDE (#141).
- [`/v1/health` contract](architecture/health_contract.md) — the six fields a live
  consumer derives behaviour from, and why changing them is a coordinated break.
- [Connect contract](architecture/connect_contract.md) — how to reach the engine at all:
  bearer scheme, one token per consumer, lifetime and the rotation procedure (#98).

## Test-data generation

- [Mock signal generator](generator/mock_signal_generator.md) — the synthetic archive the
  Testing IDE builds against before the real collector exists: what it produces, how to run
  it, and the provenance markers that keep generated data distinguishable from engine output.
- [Mock calibration](generator/mock_calibration.md) — the measured production numbers behind
  every timing and rate constant, and the divergences that remain open on purpose. Read this
  before changing a distribution.

## Development & operations

- [Migrations](development/migrations.md) — versioned schema migrations; evolving a
  populated database without drop-and-recreate.
- [Config overrides (`user_configs/`)](development/user_configs_overrides.md) — the layered
  config truth, the load-path factories, and the startup override report.
- [Database inspection](development/database_inspection.md) — pgAdmin access and the
  diagnostic CLIs.
- [Diagnostics](development/diagnostics.md) — indexed by *question*, not subsystem: is a feed
  slow or dead, what did an outage cost, why is a pipeline `partial`, did we lose articles.
- [Running as a service](development/running_as_a_service.md) — the NSSM and systemd parameters,
  why the dashboard does not come along, the stop semantics, and the reboot that is the only
  acceptance test.
- [Testing](testing.md) — the suite layout, the `paid` marker, and what each test file covers.

## Elsewhere

- **[Vision & Roadmap](https://github.com/dc-deal/FiniexRAGEngine/issues/1)** (issue #1) —
  the full vision, the phased plan, and where the build stands.
- [`../README.md`](../README.md) — project overview, quickstart, feature status.
- [`development/engineering_rules.md`](development/engineering_rules.md) — the engineering rules (conventions + design decisions).
