"""Pydantic config schema for the application — backs AppConfigManager.

Defaults mirror configs/app_config.json exactly (operator-visible, tunable).
"""
from datetime import date
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, Field, field_validator, model_validator
from finiex_auth.consumer_token_base import ConsumerTokenBase

from finiexragengine.types.config_types.report_config_types import ReportsConfig
from finiexragengine.types.ingest_types import TextNormalizerProfile
from finiexragengine.utils.quiet_minutes import quiet_minute_of_day


# The surfaces a grant can name. A closed vocabulary on purpose: this is the *producing* seam —
# an operator writing the config — so a typo like `report:source_health` must fail at boot rather
# than turn into a silent denial nobody can see (engineering_rules.md, closed vocabularies).
# `packages` and `receipts` are the signal packages' consumer surfaces, named as the collector's tick
# packages name them so one client reads both services; `package_schedule` is the operator's.
# `briefings` reads a briefing's kept issues (`briefings:<briefing_id>`), for remote maintenance.
GRANT_SURFACES: Tuple[str, ...] = ('reports', 'pipelines', 'logs', 'configs',
                                  'diagnose', 'dashboard', 'mail',
                                  'packages', 'receipts', 'package_schedule', 'briefings')


class ConsumerToken(ConsumerTokenBase):
    """One consumer's credential — the shared model (`finiex_auth`), over this engine's surfaces.

    Grammar, mandatory grants, the kill switch and `note` are the package's, documented there and
    shared with the Testing IDE (ISSUE_104). What this engine owns is the vocabulary: a grant naming
    a surface outside `GRANT_SURFACES` fails when the config is parsed, at boot.
    """
    GRANT_SURFACES = GRANT_SURFACES


class ApiConfig(BaseModel):
    """What the HTTP surface is allowed to do (ISSUE_98).

    `host`/`port` deliberately do **not** live here. They were declared and never read — the bind
    address comes solely from `server_cli --host`, so an override here would have been a silent
    no-op. Everything below *is* read, in `create_app`.
    """
    # Master switch for bearer authentication. Off only for the contract tests, which build the
    # app in scaffold-mock mode; a deployment that turns it off has to do so deliberately.
    require_auth: bool = True
    # The one documented exemption: an uptime probe needs /health without a credential. Note what
    # that publishes — journal identity, worker cadences, budget and stall state — accepted with
    # that understood (docs/architecture/health_contract.md).
    health_public: bool = True
    # `POST /{pipeline_id}/run` converts an HTTP request into OpenAI spend. Off means the route is
    # never registered — not registered and refusing, which would still exist and still be one
    # config edit from live. The engine's own workers produce the series; an external forced pass
    # is a development affordance.
    run_endpoint_enabled: bool = False
    # FastAPI's own `/docs`, `/redoc` and `/openapi.json`. They are mounted on the *app*, not on a
    # router, so no router-level dependency can reach them — an easy thing to assume is covered and
    # is not. They publish the full surface map: every route, every model, and any endpoint added
    # later. Off by default for the same reason `/run` is: a development affordance has to be
    # switched on deliberately, never inherited.
    docs_enabled: bool = False
    # Consumer bearer tokens, `name -> token`. **Empty in the tracked config, always** — the real
    # values belong in the gitignored `user_configs/app_config.json` overlay. The environment
    # variable FINIEX_API_TOKENS still wins when set, so a container or CI keeps working unchanged;
    # whichever source supplied them is reported at boot, so a config value shadowed by a stale
    # environment variable can never be a silent no-op.
    tokens: Dict[str, ConsumerToken] = Field(default_factory=dict)

    @field_validator('tokens', mode='before')
    @classmethod
    def _reject_the_bare_token_form(cls, value: Any) -> Any:
        """A plain `"name": "token"` used to be the whole entry. It is no longer enough.

        Rejected with a message rather than absorbed: silently reading it as "everything" would
        reinstate exactly the by-omission access this shape was introduced to end, and it would do
        so for the entries most likely to be old — the ones nobody has looked at in a while.
        """
        if not isinstance(value, dict):
            return value
        bare = sorted(name for name, entry in value.items() if isinstance(entry, str))
        if bare:
            raise ValueError(
                f'api.tokens entries must declare what they may reach: {", ".join(bare)} '
                f'still use the bare "name": "<token>" form. Write '
                f'{{"token": "<token>", "grants": ["*"], "note": "<who holds it>"}} instead — '
                f'["*"] for everything, or a list such as '
                f'["reports:source_health", "pipelines:crypto_sentiment"]')
        return value
    # `GET /v1/build` — version, commit, dirty flag, process start time. Public by default like
    # `/health`, and for a reason that is specific rather than general: this repository is public,
    # so a commit hash discloses nothing that is not already readable on GitHub. Behind a private
    # repository the same field fingerprints the exact version, and therefore its known defects —
    # hence a switch, so closing it later is a config edit and not a code change.
    build_info_public: bool = True
    # `GET /v1/reports/{name}` (ISSUE_104): the hard ceiling on a report's window, in days. A
    # report over an unbounded window is a full scan of the journal, and the caller is a diagnostic
    # tool that will ask for `all` on a table meant to grow for years. A request above this is
    # clamped rather than refused, and the response says which window it actually used.
    reports_max_window_days: int = 90
    # Rate limits, per client per minute. `/health` is the only route without a token, so it is the
    # only one an anonymous caller can flood; the second line bounds credential guessing.
    rate_limit_per_minute: int = 60
    auth_failures_per_minute: int = 10


class LlmConfig(BaseModel):
    """Call mechanics + model governance — deliberately WITHOUT a global model.

    The eval model is series-defining (like the prompt): each pipeline declares its own
    (`pipeline.llm.model`), so a global edit can never silently shift every signal
    series at once. This block only governs *how* calls are made and *which* models are
    admissible at all.
    """
    provider: str = 'openai'
    temperature: float = 0.1
    # Per attempt, for every family without a ceiling of its own. The reasoning family (gpt-5) takes
    # tens of seconds per call and gets its own through its model profile (ISSUE_128) — a global 90
    # would make a hung 2 s call wait as long. Outside the fingerprint: a timeout produces an error,
    # never a different score.
    timeout_seconds: int = 30
    # Retries per call after the first attempt (ISSUE_128), run by the engine rather than the SDK so
    # every attempt is recorded. The SDK's own default; bounded per pass by `pass_timeout_seconds`.
    max_retries: int = 2
    # Governance allowlist: a pipeline requesting a model outside this set fails at
    # assembly — fail fast, before any spend. Override the list in the gitignored
    # user_configs to admit e.g. a fine-tuned `ft:...` model without touching tracked config.
    allowed_models: List[str] = Field(
        default_factory=lambda: ['gpt-4o-mini', 'gpt-4o', 'gpt-5-nano', 'gpt-5-mini', 'gpt-5', 'gpt-6-luna',
                                 'gpt-6.1-terra', 'gpt-6.2-sol'])
    # Optional OpenAI-compatible endpoint (vLLM, Ollama, ...) for self-hosted models —
    # private infrastructure, so it belongs in the user_configs override.
    base_url: Optional[str] = None


class EmbeddingConfig(BaseModel):
    provider: str = 'openai'
    model: str = 'text-embedding-3-small'
    dimensions: int = 1536
    # The model's hard input limit (ISSUE_79). Model-bound like `dimensions` and not discoverable
    # from the API (`/v1/models` returns only id/created/object/owned_by), so it is declared here
    # and travels with the model: change the model and both values change together — #16's corpus
    # guard already refuses a boot when the model shifts underneath the corpus.
    max_input_tokens: int = 8192
    # Tokenizer override (ISSUE_79). None = resolve from the model via tiktoken's own table.
    # The escape hatch for a model shipped before tiktoken knows it — otherwise that is a hard
    # block on ingest with no config-level remedy.
    encoding: Optional[str] = None
    # Per-request deadline for the embeddings call (ISSUE_79). Without it the OpenAI SDK default
    # applies (600s read x 2 retries ~= 30 min) — this was the last un-timeouted network call in
    # the ingest path. Deliberately well below the worker's `pass_timeout_seconds` so the *call*
    # fails with a log line before the *pass* is abandoned without one.
    timeout_seconds: int = 60
    # Retries per batch request after the first attempt (ISSUE_128) — the LLM stage's rule, so one
    # policy covers every OpenAI call.
    max_retries: int = 2


class IngestConfig(BaseModel):
    """Acquisition-side settings that shape what enters the corpus (ISSUE_112)."""
    # The declared text treatment applied where an `Article` is built. Series-defining, so it is a
    # `config_fingerprint` leaf: it changes the vectors AND the prompt text while every provenance
    # field stays byte-identical, which is exactly the unattributable series ISSUE_109 exists to
    # prevent. Values move forward only — a corrected treatment is the next profile, never an edit
    # to this one, because archived rows stamped 'v1' record what produced their vectors.
    text_normalizer: TextNormalizerProfile = 'v1'


class VectorStoreConfig(BaseModel):
    # No `table` key: the corpus table name is owned by the migrations (ISSUE_14), not by
    # config — a config value here could only ever disagree with the schema that exists.
    backend: str = 'pgvector'
    retrieval_top_k: int = 12
    recency_window_minutes: int = 1440


class ModelPrice(BaseModel):
    """USD price per 1K tokens for one model (embeddings have output_per_1k = 0)."""
    input_per_1k: float = 0.0
    output_per_1k: float = 0.0


# Published OpenAI rates per 1K tokens — there is no pricing API, so this is a
# hand-maintained table (update it when OpenAI changes prices). Mirrors
# configs/app_config.json `pricing.models`.
_DEFAULT_MODEL_PRICES = {
    'text-embedding-3-small': ModelPrice(input_per_1k=0.00002),
    'text-embedding-3-large': ModelPrice(input_per_1k=0.00013),
    'gpt-4o-mini': ModelPrice(input_per_1k=0.00015, output_per_1k=0.0006),
    'gpt-4o': ModelPrice(input_per_1k=0.0025, output_per_1k=0.01),
    # Priced before it is used, so the variant trial (ISSUE_42 fan-out) is billed correctly from
    # its first call rather than from the moment someone notices the table has no row for it.
    'gpt-5-nano': ModelPrice(input_per_1k=0.00005, output_per_1k=0.0004),
    # The reasoning-model family beside nano, priced before first use like nano was.
    'gpt-5-mini': ModelPrice(input_per_1k=0.00025, output_per_1k=0.002),
    'gpt-5': ModelPrice(input_per_1k=0.00125, output_per_1k=0.01),
    # The successors OpenAI named when it shut gpt-5 down on 2026-12-11 (its pricing page, 2026-12-12).
    'gpt-6-luna': ModelPrice(input_per_1k=0.0001, output_per_1k=0.0005),
    'gpt-6.1-terra': ModelPrice(input_per_1k=0.001, output_per_1k=0.005),
    'gpt-6.2-sol': ModelPrice(input_per_1k=0.002, output_per_1k=0.01),
}


class PricingProbeConfig(BaseModel):
    """The weekly price-drift guard (ISSUE_67) — shadow mode, never an applier.

    **Off by default, and that is not timidity:** it makes a paid call, and nothing in this engine
    that spends money turns itself on. The operator enables it once they want the notice.

    The probe reads the vendor's published page and has a model extract the table *from that page*.
    Asking a model what prices are would be asking for the number models hallucinate; reading a
    fetched page fails the honest way instead — a layout change yields "could not read".
    """
    enabled: bool = False
    # The vendor's own price page. A URL rather than a vendor name: the day a second provider is
    # priced here, it brings its own page and nothing about this unit changes.
    source_url: str = 'https://developers.openai.com/api/docs/pricing'
    # The model that READS the page. Because the extraction is grounded in fetched text rather than
    # recalled, the cheapest allowed model is the right one — this is not a knowledge question.
    model: str = 'gpt-4o-mini'
    # Cron fields for the second job in the weekly scheduler, same shape as the weekly report's.
    # Sunday afternoon, before the weekly report at 18:00, so a drift is in hand when it is read.
    day_of_week: str = 'sun'
    hour: int = 17
    minute: int = 30
    timezone: str = 'UTC'
    # How far a price may move before it is a finding. Not zero: a page that renders 0.150 one week
    # and 0.15 the next must not produce a notice.
    epsilon_pct: float = 1.0


class ToolPrices(BaseModel):
    """Fees a call costs beside its tokens. The web search tool bills per call, and the search results the model
    reads are billed as input tokens at the model's own rate on top (the vendor's pricing page, read 2026-12-24:
    $10.00 per 1k calls)."""
    web_search_per_1k_calls: float = Field(default=10.0, ge=0.0)


class PricingConfig(BaseModel):
    """Per-model token prices — the reproducible basis for deriving USD from usage."""
    currency: str = 'USD'
    # When the table below was last held against the vendor's published rates. There is no pricing
    # API, so the table is hand-maintained — and a hand-maintained number with no date cannot be
    # audited: every USD figure this engine reports is derived from it, and nothing said how old
    # the basis was. A real `date` rather than a string, so a typo fails at load and the report can
    # render the *age*, which is the part that makes it actionable. `None` is a valid state and
    # means "not recorded" — never "current". Global rather than per model: one opens the vendor's
    # price page once, and four dates would be three rotting ones.
    #
    # Verdicts are deliberately NOT derived from this (no STALE threshold): picking a staleness
    # number here would be inventing a policy, and ISSUE_67's pricing probe is the mechanism that
    # is supposed to *check* rather than to *remind*. This field is provenance, nothing more.
    checked: Optional[date] = date(2026, 12, 12)
    models: Dict[str, ModelPrice] = Field(
        default_factory=lambda: dict(_DEFAULT_MODEL_PRICES))
    tools: ToolPrices = Field(default_factory=ToolPrices)
    # The guard that checks the table above (ISSUE_67). It never writes into it — `price_cli
    # --apply` does, with a human confirming.
    probe: PricingProbeConfig = Field(default_factory=PricingProbeConfig)


class CircuitBreakerConfig(BaseModel):
    """Cost circuit-breaker (ISSUE_47) — react to the provider's own spend limit.

    The hard stop is the provider itself: OpenAI returns HTTP 429 `insufficient_quota` at the
    account ceiling. This block only governs how we *react* — on that signal, suspend paid work,
    back off, and re-probe once per cool-off (auto-resume). `soft_daily_usd` is an optional
    warn-only early line *under* that ceiling; it never suspends (the provider stays the hard stop).
    """
    enabled: bool = True                   # master switch for the reaction
    reprobe_interval_seconds: int = 120    # cool-off before one re-probe after a quota suspend
    soft_daily_usd: float = 0.0            # warn-only day line (0 = off); does NOT suspend


class CostConfig(BaseModel):
    """Cost tracking knobs. Balance is not exposed by the API, so we derive it."""
    account_credit_usd: float = 0.0   # what you topped up; remaining ≈ credit − tracked spend
    budget_usd: float = 0.0           # optional soft cap for a spend warning (0 = off)
    circuit_breaker: CircuitBreakerConfig = Field(default_factory=CircuitBreakerConfig)   # ISSUE_47


class LoggingConfig(BaseModel):
    """File logging + rotation (ISSUE_11). The console handler stays on regardless — this
    only adds a flat, rotating file so an overnight worker run survives the scrollback and
    stays grep-able the morning after. The *level* is `AppConfig.log_level` (shared with the
    console); this block is purely the file + noise policy.
    """
    file: Optional[str] = 'logs/finiex.log'    # rotating log path; set null for console-only
    rotation: Literal['daily', 'size'] = 'daily'
    backup_count: int = 14                     # rotated files kept (daily: days; size: files)
    max_bytes: int = 10_000_000                # size-rotation only (ignored when rotation='daily')
    # Third-party loggers pinned to WARNING so the file is signal, not per-request noise
    # (httpx logs every OpenAI call at INFO — thousands a night otherwise). Since openai 3.x the
    # SDK's transport is the `httpx2` / `httpcore2` fork, so both generations are named.
    quiet_loggers: List[str] = Field(
        default_factory=lambda: ['httpx', 'httpcore', 'httpx2', 'httpcore2'])
    # Startup override report: log WHAT each user_configs/ file changes (old → new per
    # leaf, typo'd keys flagged) — once per process. False = only the compact markers.
    warn_on_override: bool = True


class SourceHealthConfig(BaseModel):
    """Source-health flagging policy (ISSUE_11, ISSUE_84) — app-wide, not per source-set.

    A feed that keeps failing (rate-limit, malformed body, TLS drop) is flagged and
    quarantined: polling pauses for a cool-off, then exactly one probe decides whether it
    recovered. The last few warnings/errors are kept per source so the Sources report /
    weekly is debugging-ready without digging through logs.

    ISSUE_84 replaced the flat 24h with the circuit-breaker shape `BudgetGuard` already owns:
    a graduated ladder, a half-open probe, and a guard against punishing feeds for what is
    plainly a local connectivity failure.
    """
    flag_after_consecutive_failures: int = 5   # consecutive fails -> flag + quarantine
    # The escalation ladder (ISSUE_84): first episode 1h, a repeat within `ladder_reset_hours`
    # 6h, the third and beyond 24h. A flat 24h treated a feed at 99.97% availability exactly
    # like one that has never answered — 3m42s of trouble on ecb_press cost a day of ingest.
    # A bare integer stays valid and means a single-rung ladder (see the validator below).
    quarantine_hours: List[int] = Field(default_factory=lambda: [1, 6, 24])
    recent_events_kept: int = 10                # capped warn/error ring per source (overview)
    # How long a feed's episodes stay "recent" for the ladder. A full window without a new
    # episode drops it back to the first rung — the memory is derived from the episode history
    # itself (a SQL count), never from a stored counter that could drift from it.
    ladder_reset_hours: int = 168               # 7 days
    # Splits the overloaded UNREACHABLE bucket: DNS/refused come back in milliseconds, a feed
    # that went quiet burns the deadline. Three orders of magnitude apart, so the cut is safe
    # anywhere in between — a failure at/above this share of the fetch deadline reads as
    # transient (short rung), below it as a durable refusal (long rung).
    deadline_ratio: float = 0.7
    # Correlated-failure guard (ISSUE_84): when this share of a pass's pollable sources fails
    # at once, the common cause is local (DNS, network, the container) and quarantining every
    # feed converts a short shared outage into a long self-inflicted one — 2026-07-29 turned
    # ~5h into ~25h that way. Its second job is protecting the ladder: without it one host
    # event escalates every healthy feed a rung.
    correlated_failure_ratio: float = 0.85
    correlated_min_pollable: int = 3            # below this a thin pass can't look "correlated"
    correlated_backoff_minutes: int = 5         # set-level pause instead of N per-feed quarantines

    @field_validator('quarantine_hours', mode='before')
    @classmethod
    def _accept_single_rung(cls, value: object) -> object:
        """`24` (the pre-ISSUE_84 shape) means a one-rung ladder — existing overrides keep working."""
        return [value] if isinstance(value, (int, float)) else value


class StallWatchdogConfig(BaseModel):
    """Worker liveness watchdog (ISSUE_75) — the engine must say when it stops working.

    On 2026-08-01 every worker stood still for nine days and nothing raised its voice: the
    process was alive, the API answered, the dashboard refreshed, the weekly cron fired. Only the
    work was gone. Detection latency was up to seven days (the weekly report's `STALE` marker).

    A worker is stalled when no pass has *completed* within `max(factor x cadence, floor_minutes)`.
    The floor carries the decision: the ingest cadence is 15s, so a bare factor of 3 would fire
    after 45 seconds and cry at every merely slow pass. With the defaults an ingest worker is
    called out after 15 minutes and an eval worker (10-minute bar close) after 30.
    """
    enabled: bool = True
    factor: int = 3              # multiples of the worker's own cadence before it counts as stalled
    floor_minutes: int = 15      # never alert earlier than this, whatever the cadence
    check_interval_seconds: int = 60      # how often the watchdog looks; cheap, in-memory only


class DiagnosticsConfig(BaseModel):
    """Self-observation the engine keeps for its own sake (ISSUE_76).

    Not metrics for a report someone reads weekly — the record that makes a *later* investigation
    read an instrument instead of guessing. ISSUE_73 shipped a hand-picked 10s fetch timeout with
    nothing to judge it by; when ecb_press timed out on 2026-08-15 the engine could not say whether
    the feed had been slow or dead, because a failed fetch left no trace of how long it took.

    The poll journal (`source_poll_log`) is the answer, and it is cheap: ~26k rows/day at the
    current cadence, ~60-70 MB at the default retention, one INSERT next to the `source_health`
    UPSERT already made per poll. `poll_log_enabled` is the kill switch all the same — diagnostics
    are worth paying for, not worth being unable to switch off.
    """
    poll_log_enabled: bool = True
    poll_log_retention_days: int = 14    # pruned once per UTC day by the writer
    # A feed whose p99 sits within this fraction of its timeout is flagged for review: it is not
    # failing yet, but it is close enough that a slow day would make it fail. 0.7 = warn from 7s
    # against the 10s default, which leaves room to react before the quarantine does it for us.
    timeout_warn_ratio: float = 0.7
    # Process-resource gauge (ISSUE_89). On 2026-08-01 the frozen process showed 5 sockets in
    # CLOSE_WAIT and 1,191 MB resident memory; neither was recorded anywhere, and the restart took
    # the measurement with it. Sampled on the stall-watchdog tick (60s) into `resource_samples`.
    resource_gauge_enabled: bool = True
    resource_retention_days: int = 14        # same window as the poll journal and the file log
    # RSS ceiling that warns once when crossed. 0 = off, and that is the shipped default on
    # purpose: the only datapoint is 1,191 MB on a *frozen* process, which is not a baseline. The
    # weekly line is what produces the number to set this from — guessing one now would be the
    # same mistake as moving a retrieval floor on a single window.
    resource_rss_warn_mb: int = 0
    # Memory census (2026-09-30), on the gauge's tick. One `[MEMORY]` line every this many minutes
    # — 10 is 144 lines a day, enough to read a slope without drowning the log. 0 = off.
    memory_log_minutes: int = 10
    # A garbage collection holds the GIL, so every thread stops for its duration. Warn when one froze
    # the process for at least this long: a healthy full collection takes well under a second, so 5 s
    # fires on paging or a runaway heap — the 10–18 min freezes of 2026-09-27..30 — and never on a
    # normal collection. 0 = off.
    gc_pause_warn_seconds: float = 5.0
    # tracemalloc frames per allocation, for the per-source-line view of `GET /v1/diagnose/memory`.
    # 0 = off, deliberately: tracing costs memory and CPU for the whole process lifetime. Set it in
    # the server overlay for a hunt (1 frame is enough for per-line growth), and back to 0 after.
    tracemalloc_frames: int = 0
    # Host-connectivity probe (2026-09-08). While the correlated guard holds the set in its
    # back-off, the engine polls nothing and therefore learns nothing: the closing event reports
    # "recovered after 5m", which is the back-off's own length and not a measurement. Eight
    # episodes in one day were all reported as exactly 5m while the neighbouring set — which never
    # crossed the ratio and kept polling — recovered on its own within a minute. The probe fills
    # that silence with two cheap syscalls per pass, and only while a back-off is in force.
    connectivity_probe_enabled: bool = True
    # A name the engine does NOT poll, deliberately: a host we fetch every 15s stays in the OS
    # resolver cache and would answer during an outage, which is precisely the effect that made
    # 2026-09-08 look like two different failures (see `connectivity_probe.py`).
    connectivity_probe_dns: str = 'cloudflare.com'
    # A literal address, so the transport is tested without a name lookup in front of it. That
    # separation is the whole point: DNS failing while TCP works is a resolver problem, both
    # failing is the path itself.
    connectivity_probe_tcp: str = '1.1.1.1:53'
    connectivity_probe_timeout_seconds: float = 3.0


class TelegramConfig(BaseModel):
    """Telegram delivery channel (ISSUE_27) — the operator's alert surface.

    `bot_token` and `chat_id` are credentials: they belong in the gitignored
    `user_configs/app_config.json` override, never in the tracked file (which carries
    empty placeholders). The bot only ever reacts to `chat_id` — commands from any
    other chat are ignored.

    Sending and command-polling are separate switches. `enabled` governs *sending* (the
    weekly report, `/report` replies); `commands_enabled` additionally runs the long-poll
    command loop. Telegram allows only **one** getUpdates consumer per bot, so a bot
    shared with another service (e.g. the data collector polling the same token) must keep
    `commands_enabled = false` here — otherwise both poll and each gets `409 Conflict`.
    Chat-triggered reports on a shared bot need a *dedicated* bot for this engine.
    """
    enabled: bool = False              # master switch: any Telegram send (weekly report)
    bot_token: str = ''                # secret — set via user_configs override
    chat_id: str = ''                  # secret — the one chat the bot serves
    poll_interval_seconds: int = 30    # long-poll timeout for the command loop
    commands_enabled: bool = False     # run the command poller (needs a bot ONLY this
                                       # process polls — see the class docstring)
    report_command: str = '/report'    # the command that triggers an on-demand report


class WeeklyReportConfig(BaseModel):
    """Weekly report schedule (ISSUE_27) — cron fields for the APScheduler job.

    Structured fields (not a raw cron string) so Pydantic validates them; they map 1:1
    onto APScheduler's CronTrigger. Requires `telegram.enabled` to actually deliver.
    """
    enabled: bool = False
    day_of_week: str = 'sun'           # CronTrigger day_of_week (mon..sun)
    hour: int = 18
    minute: int = 0
    timezone: str = 'UTC'
    # Alongside each weekly report, dump the closed-day JSONL archive (ISSUE_13 export path).
    # Incremental: only the days closed since the last export are read and written — whole buckets,
    # so it stays byte-identical to a manual `export_cli` run. Default on; `report_cli --no-export`
    # skips it.
    export_outcomes: bool = True
    export_dir: str = 'data/signal_export'   # archive root: <dir>/<stream_id>/<bucket>.jsonl


class StreamConfig(BaseModel):
    """`GET /v1/stream/{pipeline_id}` — the live signal transport (ISSUE_9).

    Two of these leaves are **served to the consumer** on `GET /v1/pipelines`
    (`heartbeat_seconds`, `replay_window_hours`), because a threshold they compute from a number we
    own must be read rather than hand-copied: a value they configure locally is a second answer to a
    question the producer already answers, and a change on our side would reach them as a false
    outage. The rest is internal.

    Bounded, unlike the rest of this file. Every leaf here has a value that is not merely unusual
    but broken — `heartbeat_seconds: 0` is a send loop, `replay_window_hours: 0` truncates every
    replay — and the bounds are what let a future config reload refuse such a value instead of
    applying it (#115).
    """
    # The transport itself, so an operator can take it down without unmounting a route.
    enabled: bool = True
    # Keep-alive cadence on EVERY view, including the ~10-minute cadence view: without it a
    # consumer's connection watchdog would have to exceed the pass interval, and a dead socket
    # would go unnoticed for longer than a pass. The consumer sets their watchdog at a multiple of
    # this (3x today), which is why it is served rather than assumed.
    heartbeat_seconds: int = Field(default=20, ge=1, le=300)
    # How far back `?since=` and `?history=N` may reach. Beyond a week a gap is an archive question
    # (#62's journal export), not a replay one — hence the ceiling rather than an open range.
    replay_window_hours: int = Field(default=24, ge=1, le=168)
    # The VOLUME bound, and it is not redundant with the window above: the window bounds *age*, and
    # when it holds nothing — a quiet weekend, a stream that stopped days ago — it clamps nothing at
    # all, so a cursor far in the past would replay the whole tail in one burst. Found on the wire
    # against the dev journal: 164 envelopes at ~34 kB is 5.5 MB, and the same shape on a
    # production-length series is orders of magnitude worse. A replay is bounded by construction
    # rather than by the window happening to be non-empty; the caller learns it was clamped from the
    # `replay_truncated` marker, whose `oldest_available_seq` names where the replay actually starts.
    #
    # 200 has a measured origin rather than a round-number one. A production frame is **38.3 kB**
    # (crypto, 9 rows, 87 source refs) / 36.9 kB (forex) — measured over the live API on 2026-08-27,
    # not the ~13.5 kB the contract text carried — so the window's own volume at M10 is 144 frames
    # ≈ 5.5 MB. A cap several times that would defeat its purpose: 200 sits just above one M10 day
    # with headroom, at ~7.7 MB per reconnect burst.
    max_replay_frames: int = Field(default=200, ge=1, le=10000)
    # Per-subscriber frame buffer. A full queue DROPS that subscriber (#9 RC-6): a slow consumer
    # must never delay a pass, and the resulting `seq` gap is visible and recoverable via `?since`.
    subscriber_queue_size: int = Field(default=64, ge=1, le=4096)
    # The Postgres LISTEN/NOTIFY channel the outcome store notifies on commit. One channel for
    # every stream; the payload carries the `pipeline_id`.
    notify_channel: str = 'finiex_outcomes'
    # Belt to NOTIFY's braces: the dispatcher sweeps forward on this interval as well, so a
    # notification lost with a dropped connection delays a frame instead of stalling a stream.
    fallback_poll_seconds: int = Field(default=5, ge=1, le=300)


class MonitoringConfig(BaseModel):
    """The outside check: a dead man's switch at an external service.

    The process pings `heartbeat_url` while it reports itself healthy, and the service raises the alarm
    when the pings stop. Every guard inside the process goes silent with the process, so a dead
    machine, a dead process and a frozen event loop can only be noticed from outside. Empty means
    off. The address is a credential — whoever holds it can report this engine healthy — so it
    belongs in the machine's `user_configs/`, and a development machine simply has none.
    """
    heartbeat_url: str = ''
    heartbeat_interval_seconds: int = Field(default=60, ge=10)


PACKAGE_WEEKDAYS: Tuple[str, ...] = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


class PackagesConfig(BaseModel):
    """Signal packages: closed UTC days of every pipeline, zipped weekly, fetched with a receipt.

    The contract is the collector's tick packages' (testingide#120), so the Testing IDE reads both
    services with one client. A package run is a child process the engine starts; the routes only
    read what it wrote. Times are UTC. The weekly run packs everything closed before 00:00 of its
    own day; a special run packs to a cutoff the operator names. Off by default: a development
    machine packs nothing unless asked to.
    """
    enabled: bool = False
    output_dir: str = 'data/packages'
    # The weekly run (UTC). Sunday 01:30: after the day cut and its quiet minutes, so the cutoff is the
    # same Sunday 00:00 the collector's tick packages use — a week's signals and ticks cover one span.
    weekday: str = 'sun'
    hour: int = Field(default=1, ge=0, le=23)
    minute: int = Field(default=30, ge=0, le=59)
    # Special runs (operator, `package_schedule` grant): their default start on the cutoff day, and the
    # limits that keep a schedule from piling packages up.
    special_hour: int = Field(default=1, ge=0, le=23)
    special_minute: int = Field(default=0, ge=0, le=59)
    special_after_seal_minutes: int = Field(default=30, ge=20, le=720)
    special_max_per_week: int = Field(default=2, ge=0, le=7)
    special_blackout_hours: int = Field(default=24, ge=0, le=72)
    # A run refuses when the disk holding `output_dir` has less free than this. The packages are small
    # (a week of every pipeline is ~11 MB zipped); the guard is against a full disk, not their size.
    min_free_percent: float = Field(default=10, ge=0, le=95)
    # A ready package without a verified receipt after this long turns the package health `degraded`.
    receipt_overdue_days: int = Field(default=14, ge=1, le=365)
    # Token names whose receipts are rehearsals: every check runs, nothing is marked delivered. The
    # operator's and the assistant's tokens belong here; a consumer's never does.
    dev_consumers: List[str] = Field(default_factory=list)
    # A package run that has not finished after this long is stopped and recorded as failed.
    pack_timeout_seconds: int = Field(default=1800, ge=60, le=7200)

    @field_validator('weekday')
    @classmethod
    def _a_known_weekday(cls, value: str) -> str:
        if value.lower() not in PACKAGE_WEEKDAYS:
            raise ValueError(f'packages.weekday {value!r} is not one of {", ".join(PACKAGE_WEEKDAYS)}')
        return value.lower()

    @model_validator(mode='after')
    def _no_start_in_the_quiet_minutes(self) -> 'PackagesConfig':
        for label, hour, minute in (('weekly', self.hour, self.minute),
                                    ('special', self.special_hour, self.special_minute)):
            if quiet_minute_of_day(hour * 60 + minute):
                raise ValueError(f'packages: the {label} time {hour:02d}:{minute:02d} UTC lies in the '
                                 'quiet minutes 23:55-00:15 UTC, where no package run starts')
        return self


class MailExtractConfig(BaseModel):
    """The extract step of one mail source (#138): which instruction, which model, how many per pass."""
    model: str = 'gpt-6.1-terra'          # gpt-5-mini until OpenAI shut it down on 2026-12-11
    prompt_name: str = 'mail_extract'
    # v2 (2026-11-09): v1 plus "the newsletter itself is never a story" and "a list pointing to other
    # articles is not either" — found by judging the first staged batch per format (#138 addendum).
    prompt_version: int = Field(default=2, ge=1)
    # Bounded so a backlog (a backfill, a provider outage) drains over several passes instead of
    # pushing one ingest pass past its deadline: ~40 s per mail against a 300 s pass.
    max_mails_per_pass: int = Field(default=3, ge=1, le=20)
    # 'live': the source extracts during its ingest pass. 'manual': the service only takes mails in and
    # delivers existing stories; extraction runs outside it (`email_extract_cli`), batch by batch — the
    # way a backlog is worked off without touching the signal pipelines' pool, budget or quota.
    mode: Literal['live', 'manual'] = 'live'


class MailboxConfig(BaseModel):
    """One mail source's mailbox, keyed by the source's `source_id` (#138).

    Kept off `SourceConfig` on purpose: every field there enters every pipeline's config fingerprint.
    The account and the app password are credentials and belong in the machine's `user_configs/`.
    """
    account: str = ''
    app_password: str = ''
    # The receiving provider's name in its own `Authentication-Results` header — the only such header
    # the sender gate reads, because headers further down are writable by whoever sent the mail.
    authserv_id: str = ''
    senders: List[str] = Field(default_factory=list)
    max_mail_bytes: int = Field(default=2_000_000, ge=10_000)
    timeout_seconds: float = Field(default=30.0, gt=0)
    extract: MailExtractConfig = Field(default_factory=MailExtractConfig)


class MailConfig(BaseModel):
    """The e-mail sources' mailboxes (#138); empty means no mail source can be built."""
    mailboxes: Dict[str, MailboxConfig] = Field(default_factory=dict)


class OutboundMailConfig(BaseModel):
    """Outbound e-mail over SMTP (the briefing's delivery) — nothing is sent until a host is set.

    The account, the password and every address are the machine's: they belong in `user_configs/`, never
    in tracked config. `from_mailbox` reuses one mail source's account and app password — a provider's
    app password usually signs both reading and sending — so a machine holds one secret rather than two.
    Set explicitly, `username` and `password` win over the mailbox.
    """
    host: str = ''
    port: int = Field(default=587, ge=1, le=65535)
    starttls: bool = True
    username: str = ''
    password: str = ''
    sender: str = ''              # the From address; empty = the account that signs in
    from_mailbox: str = ''        # a key of `mail.mailboxes` whose account and app password sign in
    timeout_seconds: float = Field(default=30.0, gt=0)


class AppConfig(BaseModel):
    version: str = '0.3.5'
    schema_version: str = '1.0'
    # Human names for the journals this engine may write into, keyed by `journal_id` — the
    # 12-char fingerprint of the database's own `system_identifier` (ISSUE_9). Reported on
    # /v1/health as `environment`; a fingerprint with no entry reports `unknown`.
    #
    # A mapping rather than a plain `environment: 'production'` string, and the difference is the
    # whole point. A free-standing label claims something about *this process*, and nothing checks
    # it — carry the config to another machine and it still says production. A label **keyed on the
    # journal's identity** claims something about a *specific database*: boot against a different
    # one and the fingerprint matches no entry, so the answer degrades to `unknown` on its own. The
    # misconfiguration announces itself instead of being inherited.
    #
    # Tracked config and this default carry ONE INERT EXAMPLE, so the shape is visible without
    # having to find the documentation. `EXAMPLE_ID` is not twelve lowercase hex characters and can
    # therefore never match a real fingerprint — it resolves nothing and names nothing.
    #
    # Real entries belong in each machine's gitignored `user_configs/app_config.json`, never here: a
    # fingerprint is a per-deployment fact, and a tracked mapping would be inherited by every fork
    # and every second instance — which would hand them a 'production' label for a database that is
    # not. That is the failure this whole design prevents, re-introduced through the config file.
    # A fresh checkout therefore names nothing and claims nothing: an unmapped journal reads
    # `unknown`, which is loud and fixable, where a wrongly inherited name would be silent.
    #
    # See `docs/development/diagnostics.md` — "Which instance am I looking at?" for the SQL that
    # reads a deployment's fingerprint.
    journal_names: Dict[str, str] = Field(
        default_factory=lambda: {'EXAMPLE_ID': 'example-only — map real ids in user_configs'})
    api: ApiConfig = Field(default_factory=ApiConfig)
    stream: StreamConfig = Field(default_factory=StreamConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    ingest: IngestConfig = Field(default_factory=IngestConfig)
    vector_store: VectorStoreConfig = Field(default_factory=VectorStoreConfig)
    pricing: PricingConfig = Field(default_factory=PricingConfig)
    cost: CostConfig = Field(default_factory=CostConfig)
    log_level: str = 'INFO'
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    # Process-wide fallback socket deadline in seconds (ISSUE_73), applied at server boot. Python's
    # own default is `None` = block forever; this bounds any socket nobody gave an explicit timeout.
    # Deliberately looser than the feed timeout — it guards unknown callers, so it errs towards
    # never interrupting a legitimately slow one. The feed path does not rely on it.
    socket_default_timeout_seconds: int = 30
    # Wall-clock deadline for one worker pass (ISSUE_74). A pass that overruns it is abandoned and
    # the worker resumes on its next tick instead of staying dead until a restart. ~15x the slowest
    # pass observed in production (eval ~18s), and deliberately BELOW the stall watchdog's floor:
    # the engine gets a chance to heal itself before it raises its voice. Note the trade — the
    # abandoned *thread* keeps running (a blocked thread cannot be cancelled), so this bounds the
    # damage rather than undoing it; ISSUE_73 removed the known cause of such a hang.
    pass_timeout_seconds: int = 300
    source_health: SourceHealthConfig = Field(default_factory=SourceHealthConfig)
    diagnostics: DiagnosticsConfig = Field(default_factory=DiagnosticsConfig)
    stall_watchdog: StallWatchdogConfig = Field(default_factory=StallWatchdogConfig)
    monitoring: MonitoringConfig = Field(default_factory=MonitoringConfig)
    mail: MailConfig = Field(default_factory=MailConfig)
    outbound_mail: OutboundMailConfig = Field(default_factory=OutboundMailConfig)
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)
    weekly_report: WeeklyReportConfig = Field(default_factory=WeeklyReportConfig)
    packages: PackagesConfig = Field(default_factory=PackagesConfig)
    # Per-report defaults a call may override (ISSUE_104) — see report_config_types.
    reports: ReportsConfig = Field(default_factory=ReportsConfig)
