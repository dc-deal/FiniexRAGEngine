"""API-facing response models (Pydantic — required for FastAPI serialization)."""
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field


class WorkerInfo(BaseModel):
    """One background worker's live status (ISSUE_10) — mirrored from WorkerState."""
    name: str
    kind: str
    interval_seconds: int
    runs: int
    last_status: str
    last_run_at: Optional[datetime] = None
    last_duration_ms: float = 0.0
    last_detail: str = ''
    # Populated only for a worker whose task ended unexpectedly — the pair that turns a silently
    # dead worker into something /health states outright rather than implying via a stale `last`.
    stopped_at: Optional[datetime] = None
    stopped_reason: str = ''


class BudgetInfo(BaseModel):
    """Cost circuit-breaker state (ISSUE_47) — is paid work suspended, and until when."""
    enabled: bool = True
    suspended: bool = False
    reason: Optional[str] = None
    retry_at: Optional[str] = None
    day_spend_usd: float = 0.0
    soft_daily_usd: float = 0.0


class StallInfo(BaseModel):
    """Worker liveness state (ISSUE_75) — which workers have gone silent, and on what threshold.

    Deliberately part of /health rather than a separate endpoint: "is anything stuck" is the
    question /health exists to answer, and in August 2026 it was the one question no surface
    could answer without a stack dump.
    """
    enabled: bool = True
    stalled: List[str] = []
    factor: int = 3
    floor_minutes: int = 15


class ResourceInfo(BaseModel):
    """Process resource state (ISSUE_89) — is this process growing?

    Served from the gauge's **live sample**, never from `resource_samples`: a health endpoint that
    depends on a diagnostic table being reachable answers the wrong question when the database is
    the thing that broke. The table is the series; this is the moment.

    Every field is optional because the gauge degrades rather than failing — a missing `psutil`
    disables it, and a platform that refuses a socket count (Windows) nulls that one field.
    """
    enabled: bool = True
    # The working set on Windows (resident memory elsewhere) — trimmed by the OS under pressure.
    rss_mb: Optional[float] = None
    # Private bytes: what the process has committed, resident or paged out (2026-09-30). Windows
    # only; null elsewhere. When the two diverge, the machine is paging this process out.
    private_mb: Optional[float] = None
    open_sockets: Optional[int] = None
    threads: Optional[int] = None
    sampled_at: Optional[str] = None
    ceiling_mb: int = 0
    over_ceiling: bool = False


class RunLockInfo(BaseModel):
    """The worker role's claim on this journal (ISSUE_126) — asked of the database, not remembered.

    Present only where there is something to claim: a process serving reads takes no lock, because
    two readers over one journal are legitimate. `held: false` means this process is producing while
    its exclusivity is gone — another instance may be writing the same stream and paying for it —
    and `reason` carries what the re-assertion was told.

    `checked_at` is when the database was last actually asked, which is not the same as when this
    response was built: the check is rate-limited so a public, unauthenticated read cannot generate
    a query per request. A consumer that cares about freshness reads it rather than assuming the
    verdict is of this instant.
    """
    held: bool = False
    since: Optional[datetime] = None
    instance_id: str = ''
    reason: Optional[str] = None
    checked_at: Optional[datetime] = None


class DispatcherStreamInfo(BaseModel):
    """One stream as the push path sees it (ISSUE_9 follow-up)."""
    pipeline_id: str
    # How far the DISPATCHER has pushed — not where the producer is. That distinction is the point:
    # this is the number that stops moving when the tail breaks, which is why it belongs here and
    # why it does not belong on the wire as a liveness signal (the heartbeat reports the producer).
    pushed_seq: int
    subscribers: int = 0
    last_advance_at: Optional[str] = None


class DispatcherInfo(BaseModel):
    """The live stream's push path (ISSUE_9 follow-up) — requested by the consumer.

    Without it the only way to notice a stalled tail is to hold a connection longer than the cadence
    and count what did not arrive. That is a fourteen-minute diagnosis for a fact the process knows
    immediately, and it is how a tail that could not open its listener served connect and replay
    correctly while pushing nothing for 22 hours.

    Kept out of `stall.stalled`, which watches *workers*: a dispatcher is not a worker, and one field
    meaning two things is how a monitor comes to read the wrong one.
    """
    enabled: bool = True
    # False while the LISTEN connection is down. The engine reconnects on its own, so a single false
    # reading is not an incident — a false reading that persists is.
    listening: bool = False
    # Why it is down, when it is. Recorded as well as logged, because the condition that produced
    # this field went unnoticed for 22 hours precisely because it existed only in a log.
    listener_error: Optional[str] = None
    channel: str = ''
    streams: List[DispatcherStreamInfo] = []


HEALTH_STATUSES: Tuple[str, ...] = ('ok', 'degraded')


class HeartbeatInfo(BaseModel):
    """What the outside check's sender did: the service sees only that pings arrived, so this says
    why they stopped — an unhealthy engine withholds them, a broken path fails them. Never the address,
    and never the reasons, which can name a private worker on this public route (the log has them)."""
    state: str = 'starting'      # 'starting' | 'ok' | 'withheld' | 'failing'
    interval_seconds: int = 0
    beats_sent: int = 0
    beats_withheld: int = 0
    beats_failed: int = 0
    last_sent_at: Optional[datetime] = None


class HealthResponse(BaseModel):
    # 'ok' | 'degraded'. A plain str with the domain kept as data (engineering_rules.md): a monitor polling
    # this endpoint must keep parsing a value a later version introduces. It was a hardcoded 'ok'
    # until 2026-08-22 — including for the 37 hours an ingest worker lay dead, which is exactly the
    # window an external check exists to catch.
    status: str = 'ok'
    service: str = 'FiniexRAGEngine'
    version: str
    # The deadline a single pass is abandoned at (ISSUE_74). Engine-level and NOT repeated under
    # each pipeline, deliberately: it is one number for every worker, and a per-pipeline copy would
    # claim to be a per-stream property. Someone would eventually set two of them differently, and
    # the engine would honour neither the second value nor the reader's expectation. When it truly
    # becomes per-pipeline, moving it is a visible contract change rather than a stable name
    # quietly changing meaning.
    #
    # A consumer needs it because it bounds how far an out-of-band pass can overtake a scheduled
    # one: past this deadline the pass is abandoned and produces nothing, so `seq` can lead
    # evidence by at most one of these (ISSUE_9 RC-4).
    pass_timeout_seconds: int
    # Which journal this engine writes into — a 12-char fingerprint of the database's own identifier
    # (ISSUE_9). Derived, never configured: a declared environment label is a claim, and a
    # mislabelled dev instance would make a rehearsal look like proof. `None` when the identifier is
    # unreadable (managed Postgres) or no store is attached (scaffold-mock mode).
    journal_id: Optional[str] = None
    # Which deployment inside that journal is producing — 12 lowercase hex, minted per schema by
    # migration 017 (ISSUE_9 follow-up). `journal_id` fingerprints the cluster and therefore cannot
    # separate production from a test schema beside it; this can, and it is the value the consumer
    # registers as a data origin. The same string is stamped on every envelope as `instance_id`, so
    # what this route reports and what the archive carries are checkable against each other.
    # `None` in scaffold-mock mode (no store) and on a journal minted before this existed.
    instance_id: Optional[str] = None
    # The worker role's claim on that journal (ISSUE_126). Absent when this process runs no
    # workers; `held: false` is the state worth watching, because it means two producers may
    # be writing one stream.
    run_lock: Optional[RunLockInfo] = None
    # The human name for the journal above, resolved through `journal_names` in the configuration
    # (ISSUE_9). `unknown` when the fingerprint has no entry — or when there is no fingerprint to
    # look up at all. Because the name is keyed on the journal's identity, a configuration carried
    # to a different database cannot carry its label with it: the lookup simply misses.
    environment: str = 'unknown'
    # Empty when the server runs without --workers (API-only mode, no background spend).
    workers: List[WorkerInfo] = []
    # Present only with real runners attached (the guard lives on the assembler, ISSUE_47).
    budget: Optional[BudgetInfo] = None
    # Present only with workers running — nothing can stall without them (ISSUE_75).
    stall: Optional[StallInfo] = None
    # Present only with workers running — the gauge rides the watchdog's tick (ISSUE_89).
    resources: Optional[ResourceInfo] = None
    # The live stream's push path (ISSUE_9). Present whenever the transport is enabled — which is
    # independent of `--workers`, because the stream is a read surface over the journal.
    stream: Optional[DispatcherInfo] = None
    # The outside check's sender (`monitoring`). Absent when this process pings nothing: no address configured, or
    # a process without workers, which has no work whose health a ping could vouch for.
    heartbeat: Optional[HeartbeatInfo] = None


class PipelineInfo(BaseModel):
    pipeline_id: str
    outcome_type: str
    market: str
    symbols: List[str]
    trigger_type: str
    # The eval cadence in SECONDS, not as the `M10` token (ISSUE_9). A consumer computes a staleness
    # threshold with the number; the token is a rendering of it, and shipping both would leave one
    # of them unread.
    #
    # Exposed because a consumer's staleness contract is derived from it: silence longer than one
    # cadence is what tells them the producer stopped, so the threshold that blocks their order
    # entry rested on a hand-copied constant. Note the direction that makes it usable — an
    # out-of-band pass makes the OBSERVED interval shorter than nominal, never longer, so the
    # cadence is an upper bound on normal quiet.
    #
    # Always present, and no longer `Optional`: it is `TriggerConfig.cadence_seconds`, which
    # resolves a timeframe first and falls back to the raw interval, so there is no configuration
    # that yields nothing. The nullable form went with the router's own second derivation of this
    # number — and a field documented as "absent when …" that can no longer be absent is exactly
    # the stale claim a reader plans around.
    cadence_seconds: int


class StreamInfo(BaseModel):
    """The stream's engine-wide numbers, served once per response (ISSUE_9).

    **Response level, not on each pipeline row** — and the placement is the point. Both values are
    properties of the engine, so a copy per pipeline would claim to be a per-stream property;
    someone would eventually set two of them differently and the engine would honour neither the
    second value nor the reader's expectation. `pass_timeout_seconds` on `/health` is engine-level
    for exactly this reason. If either ever becomes genuinely per-stream it moves to the row, which
    is a visible contract change rather than a stable name quietly changing meaning.

    Both fields are **required**. The consumer asked to depend on their presence: they intend to let
    the served value govern and keep only their own multiple (a 3x connection watchdog), so a null
    here would put a branch in their code for a state the engine cannot be in.
    """
    # Keep-alive cadence, so their watchdog is read rather than hand-copied — a change on our side
    # would otherwise arrive as a false outage.
    heartbeat_seconds: int
    # How far back `?since=`/`?history=N` may reach on the stream and the range endpoint.
    replay_window_hours: int


class PipelinesResponse(BaseModel):
    # Engine-wide facts about the transport (ISSUE_9). Every value that varies per stream lives on
    # the row below; everything that has exactly one value lives here, once.
    stream: StreamInfo
    pipelines: List[PipelineInfo]


class BuildInfo(BaseModel):
    """Which code this process is running — the `/v1/build` payload (ISSUE_65 follow-up).

    Separate from `/health` on purpose: health describes **state** and changes every second, this
    describes **identity** and is constant for the process's lifetime. Keeping them apart also
    leaves `/health`'s documented contract untouched, which a consumer depends on.

    Every field is optional because none of it may ever be worth a boot failure: a deployment
    without git (a container image, an unpacked archive) answers `null` rather than refusing to
    start. `null` therefore means "not determinable here", never "unknown version".
    """
    # The release string from app_config — moves only when a batch ships, so between two tags every
    # deploy looks identical. That gap is the reason the fields below exist.
    version: str
    commit: Optional[str] = None          # short hash, sampled ONCE at startup
    committed_at: Optional[datetime] = None
    # True when the working tree had uncommitted changes at startup. On a server reached by RDP an
    # in-place edit is plausible, and this is the difference between "which deploy is live" and
    # "...and has anyone touched it".
    dirty: Optional[bool] = None
    # The private configuration layer (`configs_private/`, its own repository): which commit of OUR
    # pipelines and prompts this process loaded. A hash says nothing about the contents, so it is as
    # public as the main commit. `None` when the layer is not checked out as a repository here.
    private_commit: Optional[str] = None
    private_dirty: Optional[bool] = None
    # The mascot set (`assets/mascot/`, its own repository since 2026-12-20): which commit of the pictures, the index
    # and the character cards this process serves and draws from. `None` when the set is not cloned here — then
    # `/v1/mascot` answers 404 and a briefing with a persona is not scheduled.
    mascot_commit: Optional[str] = None
    mascot_dirty: Optional[bool] = None
    # The shared auth package (`finiex_auth`) and whether it is an EDITABLE install — the dev state
    # in which a change is live with no pin, no bump and no commit. `None` when not installed.
    auth_package_version: Optional[str] = None
    auth_package_editable: Optional[bool] = None
    # The interpreter this process runs on (2026-09-30). The dev container ran 3.14.7 while the
    # live host ran 3.14.2 — whose incremental garbage collector let cyclic garbage pile up to 7 GB —
    # and nothing reachable from here could tell the two apart. `platform.python_version()`.
    python_version: Optional[str] = None
    # When this process started. Answers the question the hash cannot: did my restart take effect?
    started_at: datetime


class AppliedParamInfo(BaseModel):
    """One parameter as it was applied, and where it came from (ISSUE_104).

    Echoed rather than assumed. Two people comparing two answers can then see *why* they differ,
    instead of inferring it — the same lesson `SettingResolver` wrote down for boot settings, and
    the one this codebase has now relearned from a warn-only line that read as a spend cap, an
    exemption switch that removed a rate limit, and a day accumulator that resets on restart.
    """
    value: Any
    source: str                 # 'config' | 'request'
    clamped: bool = False       # true when a bound shortened what was asked for


class LogEntryInfo(BaseModel):
    """One log entry as the API returns it (2026-09-08).

    `timestamp` is **UTC**, whatever the file was written in — the formatter stamps the OS clock
    (GMT+2 on the server) while the engine itself is UTC everywhere else, and returning the raw
    prefix would make this the one surface that disagrees with the others about what time it is.
    """
    timestamp: datetime
    level: str
    message: str
    # Traceback lines beneath the entry. Carried with it rather than as their own rows: a stack
    # fragment without its head is what makes a filtered log unreadable.
    continuation: List[str] = Field(default_factory=list)


class LogPageResponse(BaseModel):
    """A bounded slice of one log stream, and what it had to leave out."""
    stream: str
    since: Optional[datetime] = None
    until: Optional[datetime] = None
    min_level: str = 'WARNING'
    matched: int = 0              # entries in range BEFORE the limit — so `truncated` is checkable
    truncated: bool = False
    # How many lines the redaction changed. Reported rather than silent: a reader trusts a log
    # line, so an altered one that does not announce itself is worse than a withheld one.
    redacted_lines: int = 0
    files_read: List[str] = Field(default_factory=list)
    entries: List[LogEntryInfo] = Field(default_factory=list)


class ReportEnvelope(BaseModel):
    """One report's payload plus what produced it."""
    report: str
    generated_at: datetime
    # Every parameter this report accepted, its applied value and its origin. Empty for a report
    # that takes none.
    params: Dict[str, AppliedParamInfo] = Field(default_factory=dict)
    # The window actually used, resolved from `params` — a convenience for the common case, never
    # a second source of truth.
    since: Optional[datetime] = None
    # The report's own shape, serialized by `utils.dataclass_json` — deliberately untyped here.
    # These are internal diagnostic shapes and must stay free to change; typing them would turn
    # every report row into an API contract, which is what the doc says this surface is not.
    data: Any


class ReportCatalogEntry(BaseModel):
    """One report as the catalog listing presents it."""
    name: str
    summary: str
    params: List[str]
    required: List[str]
    # The CONFIGURED defaults, so the listing and a call can never advertise different values.
    defaults: Dict[str, Any] = Field(default_factory=dict)


class ReportCatalog(BaseModel):
    reports: List[ReportCatalogEntry]
    max_window_days: int


class EnvelopeRange(BaseModel):
    """`GET /v1/pipelines/{id}/envelopes` — a bounded range of the series (ISSUE_9 §2).

    The collector's catch-up path, and the reason it exists rather than a flag on `/latest`:
    `/latest` returns only the newest envelope per pipeline, so everything produced between two polls
    that is no longer newest at poll time is never fetched — systematically the out-of-band breaking
    passes, which are overtaken by the next scheduled pass within one cadence period.

    **The mapping rule between this surface and the stream is worth stating once**: a condition that
    is *terminal* on the stream (`epoch_changed`, `cursor_ahead`) is a **409** here, because in both
    cases the caller's cursor is unusable and returning rows would be actively wrong. A condition
    that is a *non-terminal marker* on the stream (`replay_truncated`) is a **body field** here,
    because a truncated range still carries data the caller wants. Two renderings, one decision — the
    decision itself lives in `StreamReplay`.
    """
    pipeline_id: str
    # The epoch these envelopes belong to. Part of the archive key `(pipeline_id, stream_epoch, seq)`,
    # so a caller writing them down needs it even when it never changes.
    stream_epoch: int
    # The stream's current position, so a paging caller knows whether to ask again without guessing
    # from the row count.
    head_seq: int
    # The stored JSON, verbatim — never re-validated on the way out, for the same reason a stream
    # frame is not: a model default would rewrite an archived line and the parity claim would become
    # a claim about the model.
    envelopes: List[Dict[str, Any]] = Field(default_factory=list)
    # True when the requested `since` was older than `replay_window_hours`. Never silent: the field
    # below names the oldest position still held, so the caller learns exactly what it must fetch
    # from the journal export (#62) instead of discovering a hole later.
    truncated: bool = False
    oldest_available_seq: Optional[int] = None


class ArchiveDayEntry(BaseModel):
    """One UTC day of a stream's archive, in `GET /v1/pipelines/{id}/archive/days`."""
    day: str                 # 'YYYY-MM-DD', UTC — the export's daily bucket name
    lines: int
    # Today's UTC day, still growing: its lines keep arriving, while a closed day never changes.
    open: bool
    # Whether the daily handover (`export_cli --incremental`, the weekly auto-export) has taken this
    # day — READ from `archive_export_log`, which the archive routes never write.
    exported: bool


class BriefingIssueEntry(BaseModel):
    """One kept file of a briefing's issue: its page (`html`) or the selection it was written from (`json`)."""
    name: str
    issue_date: str                  # YYYY-MM-DD, the briefing's own zone
    slot: str                        # HH:MM — a scheduled issue at its slot, a test send at another time
    kind: str                        # 'html' or 'json'
    bytes: int


class BriefingIssueList(BaseModel):
    """`GET /v1/briefings/{briefing_id}/issues` — the kept issues, newest first."""
    briefing_id: str
    issues: List[BriefingIssueEntry] = Field(default_factory=list)


class ArchiveDays(BaseModel):
    """`GET /v1/pipelines/{id}/archive/days` — where the series starts and how big each day is, so a
    caller can plan its bounded `/archive` windows before pulling anything."""
    pipeline_id: str
    days: List[ArchiveDayEntry] = Field(default_factory=list)


class OverrideInfo(BaseModel):
    """One leaf the gitignored `user_configs/` overlay moved (2026-09-08).

    `added` and `was: null` are different statements — the tracked file having no such key, versus
    it holding an explicit `null` — and collapsing them would hide the more interesting one.
    `unknown` marks a key the validated config does not have: Pydantic ignores unknown keys, so a
    typo'd override silently does nothing, and the answer says so rather than showing it as applied.
    """
    path: str
    value: Any
    was: Any = None
    added: bool = False
    unknown: bool = False


class ConfigDocumentResponse(BaseModel):
    """One config domain as it is published: effective values, provenance, and what was masked."""
    name: str
    summary: str
    generated_at: datetime
    # The files or directories this document was merged from, tracked layer first — so a reader can
    # see that an overlay exists even when it changed nothing.
    layers: List[str] = Field(default_factory=list)
    # The effective documents keyed by id, serialized by the config views and deliberately untyped
    # here: these are the engine's own configuration shapes and must stay free to change, the same
    # reasoning `ReportEnvelope.data` carries.
    documents: Dict[str, Any] = Field(default_factory=dict)
    overrides: Dict[str, List[OverrideInfo]] = Field(default_factory=dict)
    # Paths whose value was replaced because the policy calls them a credential.
    redacted: List[str] = Field(default_factory=list)
    # Paths masked because nobody has classified them yet — a different, and much shorter-lived,
    # statement: a contract test fails as soon as a model grows a string the policy does not name.
    unclassified: List[str] = Field(default_factory=list)
    # Strings a credential *pattern* changed rather than the path policy — a secret that reached a
    # field nobody expected to hold one, such as a feed URL carrying its own key.
    scrubbed: List[str] = Field(default_factory=list)


class ConfigCatalogEntry(BaseModel):
    """One config document as the catalog lists it."""
    name: str
    summary: str
    layers: List[str] = Field(default_factory=list)
    # The ids `?id=` accepts — so a caller narrows to something that exists instead of guessing.
    ids: List[str] = Field(default_factory=list)


class ConfigCatalog(BaseModel):
    """The config documents THIS caller may read — filtered, never complete."""
    configs: List[ConfigCatalogEntry] = Field(default_factory=list)


class DashboardResponse(BaseModel):
    """One reading of the engine's live state — what the console would be showing (ISSUE_126).

    `state` is deliberately untyped, the same reasoning `ReportEnvelope.data` and
    `FeedDiagnosisResponse.diagnosis` carry: it is `DashboardSnapshot.state` serialized by
    `utils.dataclass_json`, and typing it here would turn every stage snapshot's every field into an
    API contract. The fields above it are the part that IS a contract, because a viewer cannot draw
    an honest screen without them.

    `snapshot_at` is the engine's own clock at sampling. It is what lets a viewer tell a live engine
    from a frozen fetch, and what every age on the screen must be computed against — otherwise each
    one is an engine timestamp subtracted from the viewer's clock, and the difference is invisible.

    `journal_named` is tri-state: `True` named, `False` unnamed and the warning belongs on screen,
    `None` the identity could not be established at all.
    """
    view: str
    snapshot_at: datetime
    version: str
    engine_started_at: Optional[datetime] = None
    journal_named: Optional[bool] = None
    state: Any = None


class FeedDiagnosisResponse(BaseModel):
    """One feed, probed live and diagnosed (2026-09-09).

    `diagnosis` is deliberately untyped — the same reasoning `ReportEnvelope.data` carries. It is
    `FeedDiagnosis` serialized by `utils.dataclass_json`, an internal diagnostic shape that must
    stay free to change; typing it here would turn every field of it into an API contract.
    """
    name: str
    generated_at: datetime
    source_id: str
    diagnosis: Any
    # Fields whose text a credential pattern changed before it left the process. `head` is the
    # reason this list exists: it carries bytes the remote host wrote, not this engine.
    redacted: List[str] = Field(default_factory=list)


class MemoryDiagnosisResponse(BaseModel):
    """What this process holds, counted on request (2026-09-30).

    `diagnosis` is untyped for the same reason `FeedDiagnosisResponse.diagnosis` is: it is
    `MemoryDiagnosis` serialized by `utils.dataclass_json`, an internal diagnostic shape that must
    stay free to change without every field of it becoming an API contract.
    """
    name: str
    generated_at: datetime
    diagnosis: Any


class MailWindowInfo(BaseModel):
    mails: int = 0
    items: int = 0
    rejected: int = 0


class MailSourceInfo(BaseModel):
    """One e-mail source (#138). No account and no address: what a mailbox is, not whose."""
    source_id: str
    state: str                      # 'waiting' | 'ok' | 'failing' | 'not_polled_here'
    last_poll_at: Optional[datetime] = None
    last_success_at: Optional[datetime] = None
    failing_since: Optional[datetime] = None
    failure: str = ''
    extract_mode: str = 'live'      # 'manual': this source extracts only in a separate run
    today: MailWindowInfo = MailWindowInfo()
    week: MailWindowInfo = MailWindowInfo()
    extract_backlog: int = 0


class MailStatusResponse(BaseModel):
    sources: List[MailSourceInfo] = []


class MailSampleInfo(BaseModel):
    """One extracted mail beside its source text (#138 addendum) — subscriber content, `mail:sample` only."""
    message_id: str
    subject: str = ''
    sent_at: datetime
    extract_version: int
    text: str
    stories: List[Dict[str, Any]] = []
    dropped: List[str] = []


class MailSampleResponse(BaseModel):
    sender: str
    mails: List[MailSampleInfo] = []
