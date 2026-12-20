"""FastAPI application factory."""
import asyncio
import logging
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, FastAPI
from finiex_auth.bearer_auth import build_bearer_dependency
from finiex_auth.grant_auth import build_grant_dependency
from finiex_auth.rate_limiter import RateLimiter, build_rate_limit_dependency
from finiex_auth.token_registry import TokenRegistry

from finiexragengine.api.endpoints.archive_router import build_archive_router
from finiexragengine.api.endpoints.briefing_router import build_briefing_router
from finiexragengine.api.endpoints.build_router import build_build_router
from finiexragengine.api.endpoints.envelopes_router import build_envelopes_router
from finiexragengine.api.endpoints.health_router import (
    build_health_router,
    private_worker_aliases,
)
from finiexragengine.api.endpoints.report_router import build_report_router
from finiexragengine.api.endpoints.pipelines_router import build_pipelines_router
from finiexragengine.api.endpoints.sentiment_router import build_sentiment_router
from finiexragengine.api.endpoints.log_router import build_log_router
from finiexragengine.api.endpoints.stream_router import build_stream_router
from finiexragengine.api.token_loader import load_token_registry
from finiexragengine.api.endpoints.config_router import build_config_router
from finiexragengine.api.endpoints.dashboard_router import build_dashboard_router
from finiexragengine.api.endpoints.diagnose_router import build_diagnose_router
from finiexragengine.api.endpoints.mail_router import build_mail_router
from finiexragengine.api.endpoints.mascot_router import build_mascot_router
from finiexragengine.api.endpoints.package_router import build_package_routers, public_package_names
from finiexragengine.configuration.abstract_config_view import AbstractConfigView
from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.configuration.app_config_view import AppConfigView
from finiexragengine.configuration.pipeline_config_view import PipelineConfigView
from finiexragengine.configuration.source_set_config_view import SourceSetConfigView
from finiexragengine.configuration.source_set_registry import SourceSetRegistry
from finiexragengine.core.alerts.telegram_client import TelegramClient
from finiexragengine.core.alerts.telegram_command_poller import TelegramCommandPoller
from finiexragengine.core.alerts.telegram_weekly_format import render_weekly_messages
from finiexragengine.core.alerts.weekly_scheduler import WeeklyScheduler
from finiexragengine.core.digest.briefing_job import BriefingJob, build_briefing_job
from finiexragengine.core.llm.provider_factory import build_provider
from finiexragengine.core.observability.cost_recorder import CostRecorder
from finiexragengine.core.observability.price_probe import drift_notice, probe_prices
from finiexragengine.core.observability.price_probe_store import PriceProbeStore
from finiexragengine.core.llm.model_catalog import verify_configured_models
from finiexragengine.core.llm.model_profiles import ModelProfiles
from finiexragengine.core.mail.mail_store import MailStore
from finiexragengine.core.observability.budget_guard import BudgetGuard
from finiexragengine.core.observability.build_info import sample_build_info
from finiexragengine.core.observability.health_verdict import engine_problems
from finiexragengine.core.observability.logging_setup import configure_logging
from finiexragengine.core.observability.reports.weekly_report import collect_weekly_report
from finiexragengine.core.observability.memory_census import MemoryCensus
from finiexragengine.core.observability.outside_heartbeat import OutsideHeartbeat
from finiexragengine.core.observability.resource_gauge import ResourceGauge
from finiexragengine.core.observability.resource_sample_store import ResourceSampleStore
from finiexragengine.core.observability.stall_watchdog import StallWatchdog
from finiexragengine.core.outcome.outcome_exporter import OutcomeArchiveExporter, auto_export_weekly
from finiexragengine.core.outcome.outcome_store import OutcomeStore
from finiexragengine.core.outcome.stream_dispatcher import StreamDispatcher
from finiexragengine.core.outcome.stream_replay import StreamReplay
from finiexragengine.core.packages.package_ledger import PackageLedger
from finiexragengine.core.packages.package_loop import PackageLoop, PackChildRunner
from finiexragengine.core.packages.package_schedule import PackageSchedule
from finiexragengine.core.packages.package_store import PackageStore
from finiexragengine.core.pipeline.detection_preflight import log_detection_preflight
from finiexragengine.core.pipeline.pipeline_assembler import PipelineAssembler
from finiexragengine.core.pipeline.pipeline_registry import PipelineRegistry
from finiexragengine.core.pipeline.worker_supervisor import WorkerSupervisor
from finiexragengine.core.schema.run_lock import RunLock
from finiexragengine.core.ui.dashboard_snapshot import DashboardSnapshot, sample_dashboard
from finiexragengine.core.ui.engine_stats import EngineStats
from finiexragengine.core.ui.live_display import LiveDisplay
from finiexragengine.exceptions.ragengine_errors import ConfigurationError
from finiexragengine.types.config_types.app_config_types import ApiConfig, StreamConfig
from finiexragengine.types.config_types.briefing_types import BriefingConfig

logger = logging.getLogger(__name__)


def _report_journal_identity(config_manager: AppConfigManager,
                             outcome_store: OutcomeStore) -> bool:
    """Name the journal at boot, and say so loudly when nobody has named it (ISSUE_9).

    An unnamed journal is not a broken engine — it produces and serves exactly as before. What it
    cannot do is prove *which* producer a measurement came from, and that is the whole point of the
    consumer's release certificate. Left to be discovered, it is discovered when the certificate
    comes out reading `unknown`, which is late and expensive.

    The warning carries the fingerprint and the snippet, because a warning that reports a problem
    without the value needed to fix it just moves the work.

    Returns whether the journal is named, so the live display can surface the same condition without
    resolving it a second time — `--live` suppresses the console handler, so the warning below never
    reaches an operator watching the dashboard.
    """
    journal_id = outcome_store.journal_id()
    if journal_id is None:
        logger.warning('[JOURNAL] identity unavailable — /health reports environment "unknown". '
                       'A consumer cannot record which producer it measured.')
        return False
    name = config_manager.get_config().journal_names.get(journal_id)
    if name is not None:
        logger.info('[JOURNAL] %s · %s', journal_id, name)
        return True
    # Name the ids that ARE mapped when there are any. Once the field exists, the likely mistake is
    # no longer "nobody filled it in" but "it was filled in for a different database" — a copied
    # config, a restored cluster, a second deployment. Reporting only "unnamed" would leave the
    # operator comparing two fingerprints by hand, one of which is not on screen.
    mapped = sorted(config_manager.get_config().journal_names)
    mismatch = (f' Mapped ids: {", ".join(mapped)} — none is this one.' if mapped else '')
    logger.warning(
        '[JOURNAL] %s is unnamed — /health reports environment "unknown".%s '
        'MANDATORY before a consumer connects: their release certificate records which producer it '
        'was taken against, and "unknown" makes it unfalsifiable. Add to '
        'user_configs/app_config.json (never to tracked config, it would be inherited by every '
        'fork): {"journal_names": {"%s": "production"}} · '
        'docs/development/diagnostics.md — "Which instance am I looking at?"',
        journal_id, mismatch, journal_id)
    return False


def create_app(attach_runners: Optional[bool] = None,
               start_workers: Optional[bool] = None) -> FastAPI:
    """Build the FastAPI app with pipelines loaded and routers mounted.

    Args:
        attach_runners: None (default) attaches the real staged runners when
            DATABASE_URL is set — the production path. **False forces scaffold-mock
            mode regardless of the environment** — the contract-test path: a real
            runner behind `/run` makes paid API calls, and the free suite must never
            spend budget just because DATABASE_URL/OPENAI_API_KEY happen to be set.
        start_workers: None (default) reads the FINIEX_WORKERS env flag (set by
            `server_cli --workers`). True runs the background heartbeat (ISSUE_10):
            ingest + eval workers on their own cadences — **continuous paid
            activity**, so it is opt-in, never a side effect of booting.

    Returns:
        The configured FastAPI application.
    """
    # Boot sequence: load app config → discover + validate constellations → attach the
    # real runners → build the app → mount routers. Dependencies are wired here and
    # injected into the routers (build_*_router takes them as args) — no globals.
    config_manager = AppConfigManager()
    # Live-display mode (ISSUE_26): server_cli sets FINIEX_LIVE when --live wins its TTY/workers
    # guards. In live mode rich.Live owns the terminal, so the console log handler is suppressed
    # (the rotating file keeps recording); server_cli also routed uvicorn's own logs to the file.
    # Both flags: server_cli sets FINIEX_LIVE only alongside FINIEX_WORKERS, so requiring both
    # here means a stray FINIEX_LIVE never suppresses the console without a dashboard to replace it.
    live_mode = (os.environ.get('FINIEX_LIVE') == '1'
                 and os.environ.get('FINIEX_WORKERS') == '1')
    # Levelled logging per app config (engineering_rules.md): uvicorn only configures its own loggers —
    # without this the workers' INFO pass lines (incl. spend, ISSUE_10) would be invisible.
    # configure_logging adds a console handler (unless live_mode) *and* a daily-rotating file so an
    # overnight worker run survives the scrollback (ISSUE_11), and quiets httpx's per-request noise.
    configure_logging(config_manager.get_config(), live_mode=live_mode)
    # Process-wide socket deadline (ISSUE_73). The feed path already carries its own explicit
    # timeout via `_TimeoutHandler`, on every entry point including `ingest_cli` — this is the net
    # under *any other* un-timeouted socket in a process that runs for weeks. Without it Python's
    # default is `None` (block forever), which is what cost nine days on 2026-08-01. Blast radius
    # checked: httpx (OpenAI, Telegram) sets its own timeouts and libpq is C-level, so neither is
    # affected; only sockets nobody gave a deadline inherit this one.
    socket.setdefaulttimeout(config_manager.get_config().socket_default_timeout_seconds)
    registry = config_manager.build_pipeline_registry()

    # Real staged flow (ISSUE_7) needs the pgvector Postgres; without DATABASE_URL the
    # pipelines keep their scaffold mock so the API still boots (contract tests, dev
    # without a DB). With it set, a failing attach is a hard boot error — fail fast,
    # never serve half-wired pipelines.
    database_url = os.environ.get('DATABASE_URL')
    if attach_runners is None:
        attach_runners = database_url is not None
    if start_workers is None:
        start_workers = os.environ.get('FINIEX_WORKERS') == '1'
    outcome_store = None
    supervisor = None
    budget_guard = None
    # The stream's two units (ISSUE_9): the journal tailer and the replay policy. None without a
    # database — a stream over no journal has nothing to tail and would answer every connect with a
    # cold start that is not true.
    source_sets: Optional[SourceSetRegistry] = None
    stream_dispatcher: Optional[StreamDispatcher] = None
    stream_replay: Optional[StreamReplay] = None
    # The engine's live state (ISSUE_26), injected into every worker so each pass pushes its
    # snapshot and its events. Keys are pre-registered from the same ids the supervisor builds
    # workers from, so the per-worker dicts never resize at runtime (lock-free render).
    #
    # Built whenever WORKERS run — not when a terminal is attached (ISSUE_126). It used to be gated
    # on `live_mode`, which additionally requires a TTY, so the moment the engine became a service
    # the state stopped being COLLECTED rather than merely displayed, and every `_push_stats` call
    # returned immediately. Nothing durable was lost — this is in-memory and derived from what the
    # stores already hold — but a remote viewer has nothing to read until the collection is free of
    # the display. `live_mode` now governs the renderer alone.
    #
    # The cost without a display is two bounded deques and a handful of dataclasses per pass.
    # Tri-state, and initialised here rather than inside the attach block: `None` means the
    # journal identity was never established (no store to ask), which a viewer must be able to
    # tell apart from 'established and unnamed'. It also removes a latent NameError — the only
    # assignment sits behind `attach_runners`, and the reader behind `live_mode`.
    journal_named: Optional[bool] = None
    # The worker role's claim on this journal (ISSUE_126) — None when this process runs no
    # workers, which is the case where a second instance is harmless.
    run_lock: Optional[RunLock] = None
    engine_stats: Optional[EngineStats] = None
    if start_workers:
        pipeline_ids = [pipeline.get_config().pipeline_id for pipeline in registry.list_pipelines()]
        # The sets the supervisor will start a worker for: the pipelines' own plus every collect set
        # (#137), so the dashboard pre-registers a row for each.
        source_set_ids = sorted({pipeline.get_config().source_set
                                 for pipeline in registry.list_pipelines()}
                                | set(config_manager.build_source_set_registry().collect_set_ids()))
        # One MAIL row per active e-mail source in a set that gets a worker (#138).
        mail_source_ids = sorted(
            source.source_id
            for source_set in config_manager.build_source_set_registry().list_sets()
            if source_set.source_set_id in source_set_ids
            for source in source_set.active_sources() if source.type == 'email')
        engine_stats = EngineStats(source_set_ids=source_set_ids, pipeline_ids=pipeline_ids,
                                   mail_source_ids=mail_source_ids)
    if attach_runners:
        if not database_url:
            raise RuntimeError('attach_runners=True requires DATABASE_URL')
        assembler = PipelineAssembler(config_manager, database_url)
        # One writer per journal (ISSUE_126), claimed HERE — after the schema and identity guards
        # have run (the assembler's constructor), and before anything with a side effect: before the
        # runners are built, before the free model check reaches the provider, before the detection
        # preflight and long before Telegram or the API bind. The collector's refusal sat after all
        # of those, so their second instance announced "started" to the operator's phone and only
        # then discovered it was not allowed to run — once per restart cycle, under a manager that
        # restarts on exit.
        #
        # Only the WORKER role is claimed. Two processes serving reads over one journal are
        # legitimate and useful; two producing are not.
        if start_workers:
            instance_id = assembler.get_outcome_store().instance_identity()
            if instance_id is not None:
                run_lock = RunLock(database_url, instance_id)
                run_lock.acquire()
        # Worker mode (ISSUE_10): acquisition belongs to the ingest workers' clocks,
        # so the API runners are built ingest-less — /run cannot double-ingest next
        # to a running worker. Without workers, /run stays self-contained as before.
        assembler.attach_all(registry, include_ingest=not start_workers)
        # /latest serves from the same store every runner persists into (ISSUE_8).
        outcome_store = assembler.get_outcome_store()
        # Which journal this engine writes into, and whether anyone has named it (ISSUE_9).
        journal_named = _report_journal_identity(config_manager, outcome_store)
        # The cost circuit-breaker state is surfaced on /health (ISSUE_47).
        budget_guard = assembler.get_budget_guard()
        # Startup model check (ISSUE_40): free provider call, soft by design — a typo'd
        # or retired model (eval allowlist AND the corpus-binding embedding model) warns
        # loudly here instead of failing a paid run later; an unreachable provider only
        # logs (the allowlist stays the hard gate).
        verify_configured_models(config_manager.get_config())
        # How each eval model will be called (temperature, strict output), once per model.
        ModelProfiles().announce(pipeline.get_config().llm.model
                                 for pipeline in registry.list_pipelines())
        # Detection-threshold preflight (ISSUE_106) — the same idiom one domain over: the three
        # `DetectionConfig` thresholds only mean something relative to the feeds that actually run,
        # and nothing checked them until now. Warns, never refuses: an over-ambitious threshold is
        # a degraded feature, and blocking boot on it would take the engine down over a quarantined
        # feed. Read through the registry factory, so the `user_configs/` overlay is honoured — a
        # per-machine `enabled: false` is precisely what moves these counts.
        # Built once and KEPT (2026-09-08): the preflight was reading it and dropping it, and
        # `/v1/configs/source_sets` has to answer from the catalogue this process loaded rather
        # than from a fresh read of files that may have moved since boot.
        source_sets = config_manager.build_source_set_registry()
        log_detection_preflight(source_sets.list_sets())
        # The live stream's journal tailer (ISSUE_9). Built whenever there is a store and the
        # transport is enabled — deliberately NOT gated on `start_workers`: the stream is a read
        # surface over the journal, so it serves a journal another process writes. That is what lets
        # a dev instance serve the live contract to a consumer without making a single paid call.
        stream_config = config_manager.get_config().stream
        if stream_config.enabled:
            stream_dispatcher = StreamDispatcher(
                outcome_store, database_url,
                notify_channel=stream_config.notify_channel,
                fallback_poll_seconds=stream_config.fallback_poll_seconds,
                subscriber_queue_size=stream_config.subscriber_queue_size)
            stream_replay = StreamReplay(outcome_store, stream_config.replay_window_hours,
                                         stream_config.max_replay_frames)
        if start_workers:
            supervisor = WorkerSupervisor(
                assembler, registry,
                pass_timeout_seconds=config_manager.get_config().pass_timeout_seconds,
                engine_stats=engine_stats,
                diagnostics=config_manager.get_config().diagnostics)
    else:
        if start_workers:
            raise RuntimeError('workers need real runners — set DATABASE_URL '
                               '(scaffold-mock mode cannot ingest or evaluate)')
        logger.warning('runners not attached — pipelines run in scaffold-mock mode')

    # Worker liveness watchdog (ISSUE_75): reads the supervisor's own WorkerStates, so it needs no
    # new capture — only workers can stall, hence the gate. Its alert sink is wired further down,
    # once the Telegram client exists; detection and logging work regardless of delivery.
    stall_watchdog: Optional[StallWatchdog] = None
    # Process resource gauge (ISSUE_89) — rides the watchdog's tick rather than opening a second
    # loop on the same cadence. Gated on workers for the same reason the watchdog is: an API-only
    # process has nothing accumulating worth a fourteen-day series. The gauge disables itself when
    # psutil is missing, so a deploy that forgot `pip install` degrades instead of failing to boot.
    resource_gauge: Optional[ResourceGauge] = None
    # Memory census (2026-09-30): built in every process, because `GET /v1/diagnose/memory` is worth
    # answering even without workers; its tick-side half rides the gauge below. The collector hook
    # is installed by the lifespan, not here, so an app that never starts (a test's TestClient
    # without a context) leaves `gc.callbacks` untouched.
    memory_census = MemoryCensus(
        tracemalloc_frames=config_manager.get_config().diagnostics.tracemalloc_frames)
    heartbeat: Optional[OutsideHeartbeat] = None
    if supervisor is not None:
        stall_watchdog = StallWatchdog(config_manager.get_config().stall_watchdog,
                                       supervisor.states)
        diagnostics = config_manager.get_config().diagnostics
        resource_gauge = ResourceGauge(
            store=(ResourceSampleStore(
                database_url, retention_days=diagnostics.resource_retention_days)
                if database_url else None),
            enabled=diagnostics.resource_gauge_enabled,
            rss_warn_mb=diagnostics.resource_rss_warn_mb,
            census=memory_census,
            memory_log_minutes=diagnostics.memory_log_minutes,
            gc_pause_warn_seconds=diagnostics.gc_pause_warn_seconds)
        stall_watchdog.set_gauge(resource_gauge)
        # The outside check: only where workers run, because a ping vouches for the work, and only
        # where this machine was given an address — a development machine has none.
        monitoring = config_manager.get_config().monitoring
        if monitoring.heartbeat_url:
            heartbeat = OutsideHeartbeat(monitoring, lambda: engine_problems(
                supervisor.states(), stall_watchdog.stalled_workers(),
                run_lock.status()['held'] if run_lock is not None else None))

    # Operator alert surface (ISSUE_27): /report command loop + the weekly cron. Lives in
    # the API process like the workers (guaranteed event loop); pure store reads + a
    # Telegram send — no paid calls, so no FINIEX_WORKERS gate, but the report needs the
    # store: DATABASE_URL gates it alongside the credentials.
    telegram_client: Optional[TelegramClient] = None
    command_poller: Optional[TelegramCommandPoller] = None
    weekly_scheduler: Optional[WeeklyScheduler] = None
    weekly_jobs: Dict[str, Any] = {}
    telegram_cfg = config_manager.get_config().telegram
    weekly_cfg = config_manager.get_config().weekly_report
    if telegram_cfg.enabled:
        if not (telegram_cfg.bot_token and telegram_cfg.chat_id and database_url):
            logger.warning('telegram.enabled but bot_token/chat_id (user_configs) or '
                           'DATABASE_URL missing — alert surface stays off')
        else:
            telegram_client = TelegramClient(telegram_cfg)

            async def _weekly_messages() -> List[str]:
                # Build off-loop (sync psycopg reads) — the API stays responsive.
                report = await asyncio.to_thread(collect_weekly_report,
                                                 config_manager, database_url)
                return render_weekly_messages(report)

            async def _send_weekly() -> None:
                # Durable artifact first: dump the closed-day archive (default on), independent
                # of delivery — a failed Telegram send must not cost the export. Off-loop: it is
                # blocking DB reads + file writes.
                result = await asyncio.to_thread(auto_export_weekly, weekly_cfg, database_url)
                if result is not None:
                    logger.info('weekly export: %d file(s), %d line(s) → %s',
                                len(result.files), result.total_lines, weekly_cfg.export_dir)
                await telegram_client.send_messages(await _weekly_messages())

            # The command poller is a separate opt-in: it long-polls getUpdates, and
            # Telegram allows only one poller per bot — so it stays off unless this engine
            # owns a bot no other service polls (see TelegramConfig). Sending (the weekly
            # cron below) is unaffected and works on a shared bot.
            if telegram_cfg.commands_enabled:
                command_poller = TelegramCommandPoller(telegram_client, telegram_cfg,
                                                       _weekly_messages)
            async def _run_price_probe() -> None:
                """The weekly price-drift guard (ISSUE_67) — read, record, notify, write nothing.

                Off the loop: it fetches a page and makes an LLM call, both blocking. The notice
                goes out on a drift AND on an unreadable page, because a guard that has quietly
                stopped working is the state nobody discovers on their own.
                """
                probe_cfg = config_manager.get_config().pricing.probe
                pricing = config_manager.get_config().pricing
                provider = build_provider(
                    config_manager.get_config().llm, probe_cfg.model,
                    cost_recorder=CostRecorder(database_url, pricing), section='calibration')
                result = await asyncio.to_thread(
                    probe_prices, pricing, provider, source_url=probe_cfg.source_url,
                    probe_model=probe_cfg.model, epsilon_pct=probe_cfg.epsilon_pct)
                await asyncio.to_thread(
                    PriceProbeStore(database_url).record, pricing, result.prices,
                    source_url=probe_cfg.source_url, probe_model=probe_cfg.model,
                    readable=result.readable)
                if result.clean:
                    logger.info('[PRICE] probe ok — %d model(s) match the page', len(result.prices))
                    return
                logger.warning('[PRICE] %s', drift_notice(result))
                await telegram_client.send_message(drift_notice(result))

            if weekly_cfg.enabled:
                probe_cfg = config_manager.get_config().pricing.probe
                weekly_jobs = dict(
                    config=weekly_cfg, send_weekly=_send_weekly,
                    probe_config=probe_cfg if probe_cfg.enabled else None,
                    run_probe=_run_price_probe if probe_cfg.enabled else None)
            # Give the watchdog a voice (ISSUE_75). Without Telegram it still detects and logs —
            # delivery is the optional half, so a missing credential degrades the alert, never
            # the detection.
            if stall_watchdog is not None:
                stall_watchdog.set_alert(telegram_client.send_message)
            # The same voice for a set-wide connectivity failure (ISSUE_84). The watchdog cannot
            # cover this one: during a connectivity outage every ingest pass still *completes*,
            # it just fails every poll — so without this the condition is silent until the
            # weekly report.
            if supervisor is not None:
                supervisor.set_host_alert(telegram_client.send_message)

    # The operator's briefing: one e-mail issue per enabled briefing on its own schedule, in the scheduler
    # above but independent of Telegram. Only where the workers run — a paid call and a send belong to the one
    # process that holds this journal's run lock, so a second, API-only process on the same journal never sends
    # the same issue again. A briefing that does not assemble (no outbound account, a template missing, a model
    # outside the allowlist) is reported and left out; it never stops the engine whose signals it reports on.
    briefing_jobs: List[Tuple[BriefingConfig, Callable[[], Awaitable[None]]]] = []
    if start_workers and database_url:
        try:
            briefings = config_manager.build_briefing_registry().list_briefings()
        except ConfigurationError as exc:
            logger.error('briefings not loaded — none scheduled: %s', exc)
            briefings = []
        for briefing in briefings:
            if not briefing.enabled:
                continue
            try:
                job = build_briefing_job(config_manager, database_url, briefing.briefing_id,
                                         budget_guard=budget_guard)
            except ConfigurationError as exc:
                logger.error('briefing %s not scheduled: %s', briefing.briefing_id, exc)
                continue
            if job.sender is None or not briefing.recipients:
                logger.warning('briefing %s enabled but %s — not scheduled', briefing.briefing_id,
                               'outbound_mail is not configured' if job.sender is None else 'it has no recipients')
                continue

            async def _send_briefing(job: BriefingJob = job) -> None:
                await asyncio.to_thread(job.run, datetime.now(timezone.utc), send=True)

            briefing_jobs.append((briefing, _send_briefing))
    if weekly_jobs or briefing_jobs:
        weekly_scheduler = WeeklyScheduler(**weekly_jobs, briefings=briefing_jobs)

    # Live terminal dashboard (ISSUE_26): only when live mode won its guards in server_cli AND
    # workers run — it renders the workers' shared EngineStats plus the live BudgetGuard state on
    # an interval. The console log handler is already suppressed above, so it owns the terminal.
    # Built after the watchdog so it can read its stall set: one threshold definition, not two.
    live_display: Optional[LiveDisplay] = None
    if live_mode and supervisor is not None and engine_stats is not None:
        live_display = LiveDisplay(engine_stats, budget_guard=budget_guard,
                                   stall_watchdog=stall_watchdog,
                                   resource_gauge=resource_gauge,
                                   worker_count=len(supervisor.states()),
                                   states_provider=supervisor.states,
                                   version=config_manager.get_config().version,
                                   journal_named=journal_named)

    # The same state, for a viewer somewhere else (ISSUE_126 Phase 2). A closure rather than eight
    # parameters into the router: a router is transport, and this is where the collaborators live.
    # Left `None` when nothing is collecting, so the route answers 503 with a reason instead of
    # drawing zeros — an engine with no workers and an engine with nothing happening look identical
    # on a panel, and they are different facts.
    # Sampled once, so it describes the code THIS process imported rather than whatever the working
    # tree holds at request time (see `build_info.sample_build_info`). One sample, two consumers:
    # `/v1/build` and the dashboard's `engine_started_at` — so the uptime a viewer draws and the
    # start time that route reports cannot disagree.
    build_info = sample_build_info(config_manager.get_config().version)
    dashboard_provider: Optional[Callable[[], DashboardSnapshot]] = None
    if engine_stats is not None:
        stats = engine_stats                     # non-Optional binding for the closure below
        states_provider = supervisor.states if supervisor is not None else None

        def sample_engine_dashboard() -> DashboardSnapshot:
            """One reading, with every verdict taken on this side of the wire."""
            return sample_dashboard(stats,
                                    version=config_manager.get_config().version,
                                    engine_started_at=build_info.started_at,
                                    journal_named=journal_named,
                                    budget_guard=budget_guard,
                                    stall_watchdog=stall_watchdog,
                                    resource_gauge=resource_gauge,
                                    states_provider=states_provider)

        dashboard_provider = sample_engine_dashboard

    # Signal packages (testingide#120): closed days of every pipeline, zipped weekly for the Testing IDE
    # on the collector's contract. Only with a journal and `packages.enabled`. The engine keeps the
    # clock and serves the files; every run is a child process (`package_loop`), so a run's memory is
    # returned when it exits and a pass of the signal pipelines never waits behind it. Independent of
    # Telegram, unlike the weekly report's scheduler — Telegram only carries the run report when set up.
    packages_cfg = config_manager.get_config().packages
    package_store: Optional[PackageStore] = None
    package_ledger: Optional[PackageLedger] = None
    package_schedule: Optional[PackageSchedule] = None
    package_loop: Optional[PackageLoop] = None
    package_runner: Optional[PackChildRunner] = None
    if packages_cfg.enabled and database_url:
        package_root = Path(packages_cfg.output_dir)
        package_store, package_ledger = PackageStore(package_root), PackageLedger(package_root)
        package_schedule = PackageSchedule(
            package_root, packages_cfg,
            lambda: sorted(pipeline.get_config().pipeline_id for pipeline in registry.list_pipelines()))
        package_runner = PackChildRunner(packages_cfg.pack_timeout_seconds)
        package_loop = PackageLoop(package_schedule, package_ledger, package_runner,
                                   on_report=telegram_client.send_message if telegram_client else None)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The background heartbeat lives inside the server process: started once the
        # event loop exists, stopped on shutdown after in-flight passes finish.
        live_task: Optional[asyncio.Task] = None
        watchdog_task: Optional[asyncio.Task] = None
        heartbeat_task: Optional[asyncio.Task] = None
        stream_task: Optional[asyncio.Task] = None
        package_task: Optional[asyncio.Task] = None
        # Before anything allocates in earnest: the collector hook times every pause from here on,
        # and tracemalloc (when configured) only sees allocations made after it starts.
        memory_census.install()
        # The dispatcher first: a subscriber attaching in the first milliseconds of the process must
        # find a tail already running, and it costs nothing when nobody is watching (a stream with no
        # subscriptions is not read at all).
        if stream_dispatcher is not None:
            stream_task = asyncio.create_task(stream_dispatcher.run(), name='stream-dispatcher')
        if supervisor is not None:
            await supervisor.start_all()
        # Watch the workers from the moment they exist (ISSUE_75) — a stall during the very first
        # passes is exactly as blinding as one on day nine.
        if stall_watchdog is not None:
            watchdog_task = asyncio.create_task(stall_watchdog.run(), name='stall-watchdog')
        if heartbeat is not None:
            heartbeat_task = asyncio.create_task(heartbeat.run(), name='outside-heartbeat')
        # The dashboard renders on its own task once the workers exist (ISSUE_26).
        if live_display is not None:
            live_task = asyncio.create_task(live_display.run(), name='live-display')
        if command_poller is not None:
            await command_poller.start()
        if weekly_scheduler is not None:
            weekly_scheduler.start()
        if package_loop is not None:
            package_task = asyncio.create_task(package_loop.run(), name='package-loop')
        yield
        # The package clock first: no run starts during the drain, and one in flight is stopped — it
        # leaves a `.part` and a lock that the next run cleans up and takes over.
        if package_loop is not None:
            await package_loop.stop()
            if package_runner is not None:
                package_runner.terminate()
            if package_task is not None:
                package_task.cancel()
                await asyncio.gather(package_task, return_exceptions=True)
        if weekly_scheduler is not None:
            weekly_scheduler.stop()
        if command_poller is not None:
            await command_poller.stop()
        if telegram_client is not None:
            await telegram_client.close()
        # Silence from here on: the drain is not something to vouch for, and the outside check's
        # grace period is what absorbs a restart. Cancelled, so a ping in flight cannot hold it up.
        if heartbeat is not None:
            await heartbeat.stop()
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                await asyncio.gather(heartbeat_task, return_exceptions=True)
            await heartbeat.close()
        # Stop watching before the workers drain — an orderly shutdown is not a stall.
        if stall_watchdog is not None:
            await stall_watchdog.stop()
            if watchdog_task is not None:
                await watchdog_task
        if supervisor is not None:
            await supervisor.stop_all()
        # After the workers: nothing new commits from here, so the tail can end having delivered
        # everything the last pass produced.
        if stream_dispatcher is not None:
            await stream_dispatcher.stop()
            if stream_task is not None:
                stream_task.cancel()
                await asyncio.gather(stream_task, return_exceptions=True)
        # Stop the display last, so it shows the drained state, then releases the terminal.
        if live_display is not None:
            await live_display.stop()
            if live_task is not None:
                await live_task
        # Last, because nothing may still be writing when the claim goes (ISSUE_126). A hard kill
        # skips this and costs nothing: the lock is session-scoped, so the database drops it with the
        # connection — which is the whole reason it is not a file.
        if run_lock is not None:
            run_lock.release()
        memory_census.uninstall()

    # The interactive schema surfaces (ISSUE_98). FastAPI mounts them on the app itself, so the
    # protected router's dependency never sees them — passing None is the only way to keep them
    # off. They map the entire API for anyone who asks, so they are opt-in like `/run`.
    api_config = config_manager.get_config().api
    docs = api_config.docs_enabled
    app = FastAPI(
        title='FiniexRAGEngine',
        version=config_manager.get_config().version,
        lifespan=lifespan,
        docs_url='/docs' if docs else None,
        redoc_url='/redoc' if docs else None,
        openapi_url='/openapi.json' if docs else None,
    )
    # ISSUE_98 — the HTTP surface splits in two, and the split IS the security design.
    #
    # The bearer dependency sits on the protected `APIRouter` itself, never on individual routes,
    # so a route added later inherits it *by construction*. The failure this issue exists to
    # prevent — an endpoint shipped unprotected because someone forgot a decorator — stops being
    # a thing anyone can forget. `tests/api/test_api_auth.py` asserts it on a route registered inside
    # the test, so the guarantee is checked rather than described.
    #
    # Which side an exempt route lands on is decided here, once, and it is mounted on exactly one
    # of the two. `health_public: false` used to leave /health on the app regardless — public, and
    # *unthrottled*, because the rate limiter lives on the public wrapper. The flag documented as
    # "moves it behind the token" removed the only protection an anonymous caller met.
    # Private pipelines and source sets keep their state on the public route but not their names
    # (engineering_rules.md, "What gets published"): the aliases are fixed here, once, from the registries
    # this process loaded.
    worker_aliases = private_worker_aliases(
        [pipeline.get_config().pipeline_id for pipeline in registry.list_pipelines()
         if registry.is_private(pipeline.get_config().pipeline_id)],
        [config.source_set_id for config in source_sets.list_sets()
         if source_sets.is_private(config.source_set_id)] if source_sets is not None else [])
    health = build_health_router(config_manager, supervisor=supervisor,
                                 budget_guard=budget_guard, stall_watchdog=stall_watchdog,
                                 resource_gauge=resource_gauge, outcome_store=outcome_store,
                                 run_lock=run_lock,
                                 stream_dispatcher=stream_dispatcher,
                                 public_worker_names=worker_aliases,
                                 heartbeat=heartbeat)
    # Sampled once, here, so it describes the code THIS process imported rather than whatever the
    # working tree holds at request time (see `build_info.sample_build_info`). One sample, two
    # consumers: `/v1/build` and the dashboard snapshot's `engine_started_at` — so the uptime a
    # viewer draws and the start time this route reports cannot disagree.
    build = build_build_router(build_info)
    exempt = ((health, api_config.health_public), (build, api_config.build_info_public))
    # The package routes: health and the schedule's view are open (a consumer's park check reads them,
    # and they describe the service — private pipelines only by alias); the packages themselves are
    # behind `packages` / `receipts` / `package_schedule`. Built here because they need the token registry.
    # One registry, every user: the bearer dependency verifies against it, and each gated surface asks
    # it what a verified consumer may read (ISSUE_104). Built here rather than inside the protected
    # router so all see the identical object — a second load could disagree with the first about who
    # exists.
    tokens = load_token_registry(api_config.tokens)
    package_public: List[APIRouter] = []
    package_protected: List[APIRouter] = []
    if (package_store is not None and package_ledger is not None and package_schedule is not None
            and package_loop is not None):
        loop = package_loop
        open_packages, gated_packages = build_package_routers(
            store=package_store, ledger=package_ledger, schedule=package_schedule, config=packages_cfg,
            tokens=tokens, loop_status=loop.status,
            heartbeat_status=lambda: _package_heartbeat(heartbeat),
            packer={'program': 'finiex-rag-packages', 'version': build_info.version,
                    'commit': build_info.commit, 'dirty': build_info.dirty},
            public_names=public_package_names(
                [pipeline.get_config().pipeline_id for pipeline in registry.list_pipelines()
                 if registry.is_private(pipeline.get_config().pipeline_id)]))
        package_public.append(open_packages)
        package_protected.append(gated_packages)
    # The park's mascot (2026-12-19): its index and pictures, open — how the service presents itself, read from
    # `assets/mascot/`, the set's own repository cloned into the tree (2026-12-20) and pulled with every deploy.
    mascot = build_mascot_router(Path(__file__).resolve().parents[2] / 'assets' / 'mascot')
    app.include_router(_build_public_router(
        api_config, [router for router, is_public in exempt if is_public] + package_public + [mascot]))
    # Diagnostic reports (ISSUE_104) — protected like everything else, and only where there is a
    # store to read: without a database the catalog has nothing to answer from, and a route that
    # can only 503 is worse than one that is honestly absent.
    protected_extra = [router for router, is_public in exempt if not is_public] + package_protected
    if database_url:
        protected_extra.append(build_report_router(
            database_url, config_manager, tokens,
            max_window_days=api_config.reports_max_window_days))
    # The stream rides the protected router like everything else (ISSUE_98), and carries its own
    # `Security(..., scopes=['pipelines'])` so the grant is checked against `{pipeline_id}`.
    if stream_dispatcher is not None and stream_replay is not None:
        protected_extra.append(build_stream_router(
            stream_dispatcher, stream_replay, registry,
            config_manager.get_config().stream, build_grant_dependency(tokens)))
        # The same replay policy over plain HTTP (ISSUE_9 §2): the collector's catch-up path, and the
        # reason `/latest` is not it — everything superseded between two polls is otherwise never
        # fetched. Shares the unit, so the two surfaces cannot disagree about a cursor.
        protected_extra.append(build_envelopes_router(
            stream_replay, registry, build_grant_dependency(tokens)))
    # The series beyond the stream's replay window, in bounded windows (2026-09-13): the path a
    # retrospective takes instead of `export_cli` plus a file copy. It needs only the journal, not
    # the stream, and it is read-only against the export handover's `archive_export_log`.
    if database_url:
        protected_extra.append(build_archive_router(
            OutcomeArchiveExporter(database_url), registry, build_grant_dependency(tokens)))
        # The e-mail sources' live status (#138), behind `mail:status`. Configured mailboxes this
        # process does not poll still answer their stored counts, marked `not_polled_here`.
        protected_extra.append(build_mail_router(
            tokens, sorted(config_manager.get_config().mail.mailboxes), MailStore(database_url),
            supervisor.mail_statuses if supervisor is not None else (lambda: [])))
    # A briefing's kept issues (2026-12-19), behind `briefings:<id>` — what a file copy from the server answered.
    briefings = {briefing.briefing_id: Path(briefing.output_dir) / briefing.briefing_id
                 for briefing in config_manager.build_briefing_registry().list_briefings()}
    protected_extra.append(build_briefing_router(briefings, build_grant_dependency(tokens)))
    app.include_router(_build_protected_router(
        registry, api_config, tokens, outcome_store=outcome_store,
        extra_routers=protected_extra,
        # The transport's engine-wide numbers, taken from the configuration THIS process runs on
        # (ISSUE_9). Passed explicitly rather than defaulted, so the listing cannot serve a value
        # the engine is not using.
        stream=config_manager.get_config().stream,
        # The path THIS process actually writes to (2026-09-08). Passed rather than re-resolved in
        # the router for the same reason `stream` is: the route must never serve a file the engine
        # is not using, and a caller cannot name one.
        log_file=config_manager.get_config().logging.file,
        # The effective configuration, as views over the objects this process booted with
        # (2026-09-08). Built here because only `create_app` knows which registries the engine
        # actually loaded; the views own the redaction, so nothing downstream can skip it.
        config_views=_build_config_views(config_manager, registry, source_sets),
        # The feed catalogue this process polls (2026-09-09) — the diagnose route resolves a
        # `source_id` against it, so a caller names a configured feed and never a URL.
        source_sets=source_sets,
        # What `GET /v1/diagnose/memory` counts from (2026-09-30).
        memory_census=memory_census,
        # The live state this process collects (ISSUE_126 Phase 2), or None when nothing does.
        dashboard_provider=dashboard_provider))
    return app


def _package_heartbeat(heartbeat: Optional[OutsideHeartbeat]) -> Dict[str, Any]:
    """The engine's outside heartbeat in the package health's shape (the collector's keys)."""
    if heartbeat is None:
        return {'enabled': False, 'sent': 0, 'withheld': 0, 'failed': 0}
    status = heartbeat.status()
    return {'enabled': True, 'sent': status.get('beats_sent'), 'withheld': status.get('beats_withheld'),
            'failed': status.get('beats_failed')}


def _build_config_views(config_manager: AppConfigManager,
                        registry: PipelineRegistry,
                        source_sets: Optional[SourceSetRegistry]
                        ) -> Dict[str, AbstractConfigView]:
    """The three config documents, over the objects this process runs on (2026-09-08).

    `source_sets` is None in scaffold-mock mode (no database, so no ingest catalogue was loaded).
    The document is then simply absent from the catalog rather than served from a second read: a
    surface that says "what this engine runs" must not answer for something it never loaded.
    """
    views: List[AbstractConfigView] = [AppConfigView(config_manager),
                                       PipelineConfigView(registry)]
    if source_sets is not None:
        views.append(SourceSetConfigView(source_sets))
    return {view.NAME: view for view in views}


def _build_public_router(api_config: ApiConfig, routers: List[APIRouter]) -> APIRouter:
    """The documented exemptions from authentication, and nothing else.

    `/health` because an uptime probe needs it without a credential — and what that publishes is not
    a bare `ok`: journal identity, worker cadences, budget and stall state. `/v1/build` because a
    commit hash of a public repository discloses nothing that is not already readable on GitHub.
    Both exemptions are written down (`docs/architecture/health_contract.md`) rather than implied,
    and both are switchable: turned off, the route moves to the protected router, which is the
    behaviour the switches always claimed.

    They carry the rate limit, because they are the only routes an anonymous caller can reach at
    all. An empty list still yields a router — mounting nothing is the correct result when every
    exemption is switched off.
    """
    limiter = RateLimiter(api_config.rate_limit_per_minute)
    public = APIRouter(dependencies=[Depends(build_rate_limit_dependency(limiter))])
    for router in routers:
        public.include_router(router)
    return public


def _build_protected_router(registry: PipelineRegistry,
                            api_config: ApiConfig,
                            tokens: TokenRegistry,
                            outcome_store: Optional[OutcomeStore] = None,
                            extra_routers: Optional[List[APIRouter]] = None,
                            stream: Optional[StreamConfig] = None,
                            log_file: Optional[str] = None,
                            config_views: Optional[Dict[str, AbstractConfigView]] = None,
                            source_sets: Optional[SourceSetRegistry] = None,
                            dashboard_provider: Optional[Callable[[], DashboardSnapshot]] = None,
                            memory_census: Optional[MemoryCensus] = None
                            ) -> APIRouter:
    """Everything a token is required for — and everything added here later, automatically.

    `extra_routers` carries routers assembled by the caller: the exemptions that were switched
    *off* (a disabled exemption is simply a protected route) and the report surface, which exists
    only when a database is configured.
    """
    # Environment wins, the config overlay fills in — see `load_token_registry`. The source is
    # announced below rather than inferred: a value in `user_configs` silently shadowed by a stale
    # environment variable is precisely the kind of no-op that costs an afternoon to find.
    if api_config.require_auth and tokens.is_empty():
        # A hard boot failure, not a warning. Starting unprotected because an environment variable
        # was missing is precisely the accident ISSUE_98 was written about, and a warning in a log
        # nobody reads at 3 a.m. is not a control.
        raise ConfigurationError(
            'api.require_auth is on but no consumer tokens are configured — refusing to serve an '
            'unauthenticated API. Set them in user_configs/app_config.json under api.tokens, or '
            'out of band as FINIEX_API_TOKENS="<consumer>:<token>" (never in a pasteable startup '
            'script) · see docs/architecture/connect_contract.md')

    guards = []
    if api_config.require_auth:
        auth_limiter = RateLimiter(api_config.auth_failures_per_minute)
        guards.append(Depends(build_bearer_dependency(tokens, auth_limiter)))
        # Each consumer with what it may read and who holds it. A scope that is only in a config
        # file is a scope nobody checks; announced at boot it is one line in the log an operator
        # already reads (the same reasoning as SettingResolver's [SETTING] lines).
        for name in tokens.names():
            note = tokens.note_of(name)
            logger.info('[AUTH] token %s · grants: %s%s', name, tokens.grants_of(name),
                        f' · {note}' if note else '')
        for name in tokens.inactive_names():
            # A switched-off token is not an absent one, and the difference is exactly what an
            # operator needs when a consumer reports that nothing works.
            logger.warning('[AUTH] token %s · INACTIVE (configured but switched off)', name)
        logger.info('[AUTH] %d consumer token(s) · /health %s · POST /run %s',
                    len(tokens.names()),
                    'public' if api_config.health_public else 'protected',
                    'enabled' if api_config.run_endpoint_enabled else 'DISABLED')
    else:
        # Scaffold-mock and contract tests. Loud, because an unauthenticated engine reachable from
        # anywhere is the state this issue closed.
        logger.warning('[AUTH] authentication is OFF (api.require_auth=false) — every route is '
                       'open to anyone who can reach this process')

    protected = APIRouter(dependencies=guards)
    for router in extra_routers or ():
        protected.include_router(router)
    # Each domain router declares its own surface with `Security(..., scopes=[...])`; the bearer
    # dependency above runs first (outer router before inner), so `request.state.consumer` is set
    # by the time a grant is checked.
    grant = build_grant_dependency(tokens)
    # `stream` is required by the listing router on purpose; this helper defaults it only for
    # callers that do not exercise the field (the auth and scope suites), never for `create_app`.
    protected.include_router(build_pipelines_router(
        registry, stream if stream is not None else StreamConfig(), tokens, grant))
    protected.include_router(build_sentiment_router(
        registry, grant, outcome_store=outcome_store,
        run_enabled=api_config.run_endpoint_enabled))
    # The engine's own log (2026-09-08), on its own grant surface: no consumer holds `logs:*`
    # unless someone writes it into their token, which is the model working rather than a gap.
    protected.include_router(build_log_router(log_file, tokens))
    # The effective configuration (2026-09-08), on its own grant surface for the same reason the
    # log is: `configs:*` is written into a token deliberately or it is not reachable. Mounted even
    # when there are no views, so the surface exists and answers 404 per name rather than
    # disappearing — a route that vanishes with a boot mode is one the scope sweep cannot see.
    protected.include_router(build_config_router(config_views or {}, tokens))
    # The feed doctor (2026-09-09), on its own grant surface. The first route that reaches
    # *outward* on request rather than reading the store — bounded to one named, configured feed
    # per call, which is what keeps it a diagnostic instead of a proxy. Its second probe, the
    # memory census (2026-09-30), reaches nothing outside the process.
    protected.include_router(build_diagnose_router(source_sets, tokens, memory_census))
    # The live console's state (ISSUE_126 Phase 2), on its own grant surface. Mounted even without
    # a provider, for the same reason the config view is: a route that disappears with a boot mode
    # is a route the scope sweep cannot see. Without one it answers 503 and says why.
    protected.include_router(build_dashboard_router(tokens, dashboard_provider))
    return protected
