"""The report catalog (ISSUE_104) — one place that knows how to build every report.

A report needs two things: a window, and inputs only the *configuration* can answer —
`configured_ids`/`disabled_ids` for source health, the per-feed `timeouts` for latency, each
pipeline's episode `rules` for breaking. Until now every CLI assembled those itself, roughly twenty
lines apiece. Serving the same reports over HTTP would have meant assembling them a second time,
and two assemblies of one thing drift: ISSUE_82 spent weeks with two episode groupings that were
supposed to agree and quietly did not.

So the assembly lives here, once, and both surfaces call it. The CLIs keep their `format_*`
rendering and lose the resolution — which also returns them to what engineering_rules.md says a CLI is,
parameter reception with no logic in it.

**Every entry is a read.** `build_coverage_report` is deliberately absent and must stay absent: it
calls `QueryVectorCache.get_vector`, and a cache miss is a paid embedding call. A GET that converts
into spend is exactly the hole ISSUE_98 closed, and the way to keep it closed is for the catalog to
have no entry through which it could be reached.

Adding a report later is one entry in `_CATALOG`. It is then listed, callable, window-bounded and —
because the router mounts this behind the protected router — authenticated, without touching a
route.
"""
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.core.observability.reports.breaking_report import build_breaking_report
from finiexragengine.core.observability.reports.cost_report import (
    EvalPipelineInfo,
    build_cost_report,
)
from finiexragengine.core.observability.reports.detection_quality_report import (
    build_detection_quality_report,
)
from finiexragengine.core.observability.reports.detection_sweep_report import (
    build_detection_sweep_report,
)
from finiexragengine.core.observability.reports.generations_report import (
    build_generations_report,
)
from finiexragengine.core.observability.reports.keyword_impact_report import (
    build_keyword_impact_report,
)
from finiexragengine.core.observability.reports.keyword_sweep_report import (
    build_keyword_sweep_report,
)
from finiexragengine.core.observability.reports.no_data_report import (
    build_no_data_report,
)
from finiexragengine.core.observability.reports.retrieval_drift_report import (
    build_retrieval_drift_report,
)
from finiexragengine.core.observability.reports.perf_report import build_perf_report
from finiexragengine.core.observability.reports.prompt_drift_report import (
    build_prompt_drift_report,
)
from finiexragengine.core.observability.reports.breaking_timeline_report import (
    build_breaking_timeline_report,
)
from finiexragengine.core.observability.reports.source_health_report import (
    build_source_health_report,
)
from finiexragengine.core.observability.reports.source_latency_report import (
    build_source_latency_report,
)
from finiexragengine.core.observability.reports.mail_extract_quality_report import (
    build_mail_extract_quality_report,
)
from finiexragengine.core.observability.reports.mail_intake_report import build_mail_intake_report
from finiexragengine.core.observability.reports.story_matches_report import build_story_matches_report
from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.core.observability.reports.source_quarantine_report import (
    build_quarantine_episode,
    build_source_quarantine_report,
)
from finiexragengine.core.pipeline.breaking_episode_rule import groupings_from_configs
from finiexragengine.core.pipeline.detection_preflight import (
    check_detection_reachability,
)
from finiexragengine.core.pipeline.breaking_story_rule import (
    groupings_from_configs as story_groupings_from_configs,
)
from finiexragengine.core.observability.reports.corpus_text_report import (
    KeywordSet,
    build_corpus_text_report,
)
from finiexragengine.types.config_types.report_config_types import ReportsConfig
from finiexragengine.types.report_types import (
    AppliedParam,
    ReportListingEntry,
    ReportParams,
    ResolvedReport,
)
from finiexragengine.utils.report_window import parse_since

# One builder per entry, taking the resolved context. The signature is uniform even though the
# builders' are not: each function below owns both the resolution AND the call shape of its report,
# which is why a report with a second positional argument needs no special case anywhere else.
ReportBuilder = Callable[[str, AppConfigManager, ReportParams], Any]


# `reports.<name>` -> the defaults for the parameters this report declares. A callable rather than a
# plain dict so the values are read from the CURRENT config at call time, never frozen at import.
ConfigDefaults = Callable[[ReportsConfig], Dict[str, Any]]


@dataclass(frozen=True)
class ReportSpec:
    """What one report is called, what it accepts, and how to build it.

    `defaults` is where the config layer meets the call: it returns this report's declared defaults,
    and anything the caller supplied replaces them one key at a time. Before ISSUE_104's config
    block these were literals in this file — invisible to an operator and unreachable from
    `user_configs/`.
    """
    build: ReportBuilder
    summary: str
    params: Tuple[str, ...] = ()
    required: Tuple[str, ...] = ()
    defaults: ConfigDefaults = lambda config: {}
    # Optional last word on the resolved set, for a report where one parameter SUPERSEDES another.
    # Only `cost` needs it today, and it needs it for the promise's sake: leaving a superseded
    # default in the answer would show two values as applied when one of them was not.
    finalize: Optional[Callable[[Dict[str, Any], Dict[str, Any]], None]] = None


# --- the resolvers: config -> the inputs a report cannot derive from the store -----------------

def _source_ids(manager: AppConfigManager) -> Tuple[set, set]:
    """(configured, disabled) source ids across every set.

    `configured` is what makes an orphan detectable — a row in the store that no config references
    any more. `disabled` is a config fact the store has no column for: health records what a poll
    did, `enabled` records whether it is polled at all, and without the mark a switched-off feed
    presents its frozen last poll as a current verdict.
    """
    sets = manager.build_source_set_registry().list_sets()
    configured = {source.source_id for source_set in sets for source in source_set.sources}
    disabled = {source.source_id for source_set in sets for source in source_set.sources
                if not source.enabled}
    return configured, disabled


def _feed_timeouts(manager: AppConfigManager) -> Dict[str, int]:
    """Per-feed deadline: its own override if it has one, else its set's default (ISSUE_76).

    The journal records what happened, never what was allowed — so without this map a `p99 2.3s`
    has nothing to be near.
    """
    return {source.source_id: source.timeout_seconds or source_set.fetch_timeout_seconds
            for source_set in manager.build_source_set_registry().list_sets()
            for source in source_set.sources}


def _pipeline_configs(manager: AppConfigManager) -> List[Any]:
    """Every pipeline's config, materialised.

    A list rather than a generator on purpose: two groupings are built from it (episode and story,
    ISSUE_96), and a generator would be empty by the second.
    """
    return [pipeline.get_config() for pipeline in manager.build_pipeline_registry().list_pipelines()]


# --- the entries ------------------------------------------------------------------------------

def _build_source_health(database_url: str, manager: AppConfigManager,
                         params: ReportParams) -> Any:
    configured, disabled = _source_ids(manager)
    # `silence_days` is read from config, not from `params` (ISSUE_107): it is a verdict threshold,
    # and those are config-only by the rule in `report_config_types` — a caller must not be able to
    # make the same feed look delivering or silent.
    # A feed's declared quiet-time allowance is read from the source sets, not from `reports.`:
    # it is a fact about the feed's rhythm, and the live probe (`feed_doctor`) judges staleness
    # against the very same number. Two surfaces, one declaration.
    allowances = {source.source_id: source.expected_max_age_hours
                  for source_set in manager.build_source_set_registry().list_sets()
                  for source in source_set.sources
                  if source.expected_max_age_hours is not None}
    return build_source_health_report(
        database_url, configured, disabled_ids=disabled, allowances=allowances,
        silence_days=manager.get_config().reports.source_health.silence_days)


def _build_no_data(database_url: str, manager: AppConfigManager, params: ReportParams) -> Any:
    """Retrieval coverage — read-only over the persisted envelopes.

    Belongs on the catalog even though `coverage` deliberately does not: this one **reads
    `metadata.per_symbol_retrieval` from outcomes** and never touches the corpus or the query-vector
    cache, so there is no path from a GET into a paid embedding call. It is the only surface that
    answers the floor question and the deep tier's contribution from off the machine.
    """
    return build_no_data_report(database_url, params.since,
                                since_label=params.window_label or '7d')


def _build_perf(database_url: str, manager: AppConfigManager, params: ReportParams) -> Any:
    return build_perf_report(database_url, params.since, since_label=params.window_label or '7d')


def _eval_pipelines(manager: AppConfigManager) -> Dict[str, EvalPipelineInfo]:
    """Eval cadence and symbol count per pipeline, from the EFFECTIVE config.

    The projection has to reflect what actually runs, so a `user_configs/` override — fewer symbols,
    a different cadence — is included, and the registry's own `is_overridden` marks it.
    """
    registry = manager.build_pipeline_registry()
    return {pipeline.get_config().pipeline_id: EvalPipelineInfo(
        interval_seconds=pipeline.get_config().trigger.cadence_seconds,
        symbol_count=len(pipeline.get_config().symbols),
        overridden=registry.is_overridden(pipeline.get_config().pipeline_id))
        for pipeline in registry.list_pipelines()}


def _cost_window_supersedes_the_set(applied: Dict[str, Any], options: Dict[str, Any]) -> None:
    """A single `window` replaces the configured set, so the set is no longer 'applied'."""
    if options.get('window') is not None:
        applied.pop('windows', None)
        options.pop('windows', None)


def _build_cost(database_url: str, manager: AppConfigManager, params: ReportParams) -> Any:
    """Cost's scope is a *set* of windows — the comparison is the report's statement.

    So a per-call `window` REPLACES the set with that one window rather than appending a fourth
    nobody asked about; with no window given, the configured set stands.
    """
    # The raw expression, never `window_label`: the label is the rendering ('all-time') and the
    # expression is the input ('all'). Two vocabularies for one concept, and passing the wrong one
    # through fails only for the values where they differ.
    requested_window = params.options.get('window')
    windows = ([requested_window] if requested_window
               else params.options.get('windows', ['7d', '30d', 'all']))
    return build_cost_report(database_url, eval_pipelines=_eval_pipelines(manager),
                             credit_usd=manager.get_config().cost.account_credit_usd,
                             recent_passes=params.options.get('recent_passes', 20),
                             windows=windows,
                             # When the price table was last held against the vendor's rates —
                             # every USD figure in this report is derived from it.
                             prices_checked=manager.get_config().pricing.checked)


def _build_source_latency(database_url: str, manager: AppConfigManager,
                          params: ReportParams) -> Any:
    return build_source_latency_report(
        database_url, params.since, since_label=params.window_label or '7d',
        timeouts=_feed_timeouts(manager),
        warn_ratio=manager.get_config().diagnostics.timeout_warn_ratio)


def _build_source_quarantine(database_url: str, manager: AppConfigManager,
                             params: ReportParams) -> Any:
    return build_source_quarantine_report(
        database_url, params.source_id, params.since,
        since_label=params.window_label or '30d',
        ladder_reset_hours=manager.get_config().source_health.ladder_reset_hours)


def _build_mail_intake(database_url: str, manager: AppConfigManager, params: ReportParams) -> Any:
    return build_mail_intake_report(database_url, params.since,
                                    since_label=params.window_label or '30d')


def _build_story_matches(database_url: str, manager: AppConfigManager, params: ReportParams) -> Any:
    """Newsletter stories against every other enabled feed. The e-mail sources are the curated side; every
    other enabled source of every set — the pipelines' feeds and the collect sets alike — is the fast side,
    because the question is when a story reached the corpus at all, not whether one pipeline reads it."""
    config = manager.get_config()
    mail_ids, feed_ids = set(), set()
    for source_set in manager.build_source_set_registry().list_sets():
        for source in source_set.sources:
            if source.enabled:
                (mail_ids if source.type == 'email' else feed_ids).add(source.source_id)
    store = PgVectorStore(config.vector_store, database_url, dimensions=config.embedding.dimensions,
                          embedding_model=config.embedding.model)
    # A call that resolved nothing (the catalog's own build check) reads the configured values.
    declared = config.reports.story_matches
    options = params.options
    return build_story_matches_report(
        database_url, store, mail_source_ids=sorted(mail_ids), feed_source_ids=sorted(feed_ids),
        since=params.since, threshold=float(options.get('threshold', declared.threshold)),
        top_k=int(options.get('top_k', declared.top_k)), hours=int(options.get('hours', declared.hours)),
        since_label=params.window_label or '14d')


def _build_mail_extract_quality(database_url: str, manager: AppConfigManager,
                                params: ReportParams) -> Any:
    return build_mail_extract_quality_report(database_url, params.since,
                                             since_label=params.window_label or '30d')


def _build_quarantine_episode(database_url: str, manager: AppConfigManager,
                              params: ReportParams) -> Any:
    return build_quarantine_episode(database_url, params.source_id, params.episode_start)


def _build_breaking(database_url: str, manager: AppConfigManager, params: ReportParams) -> Any:
    configs = _pipeline_configs(manager)
    # The detection thresholds are resolved here, through the registry factory (ISSUE_106): this is
    # the report an operator opens when nothing is flagging, and "the threshold is out of reach for
    # the feeds that are running" is one of the two answers to that question. The factory matters —
    # a per-machine `enabled: false` is exactly what moves these counts.
    reachability = [check_detection_reachability(source_set)
                    for source_set in manager.build_source_set_registry().list_sets()]
    return build_breaking_report(database_url, params.since,
                                 since_label=params.window_label or '7d',
                                 rules=groupings_from_configs(configs),
                                 stories=story_groupings_from_configs(configs),
                                 reachability=reachability)


def _build_breaking_timeline(database_url: str, manager: AppConfigManager,
                             params: ReportParams) -> Any:
    return build_breaking_timeline_report(
        database_url, params.since, since_label=params.window_label or '7d',
        symbol=params.symbol or '',
        rules=groupings_from_configs(_pipeline_configs(manager)))


def _build_prompt_drift(database_url: str, manager: AppConfigManager,
                        params: ReportParams) -> Any:
    """The per-version score distribution (ISSUE_110).

    Two config inputs, and they are read differently on purpose: the **hold gate** travels inside the
    grouping and is applied to the archive at read time, while the **confirm gate** is passed for
    display only — the confirm counts come from each pass's recorded verdict, so a retune since then
    cannot rewrite what happened.
    """
    configs = _pipeline_configs(manager)
    return build_prompt_drift_report(
        database_url, params.since, since_label=params.window_label or '30d',
        rules=groupings_from_configs(configs),
        confirm_thresholds={config.pipeline_id: config.breaking.urgency_threshold
                            for config in configs},
        # A verdict threshold, so read from config rather than from `params` — a caller must not be
        # able to make the same weekday cell read solid or thin.
        min_scored=manager.get_config().reports.prompt_drift.min_scored)


def _keyword_sets(manager: AppConfigManager) -> List[KeywordSet]:
    """Each source-set's detection vocabulary, gate and per-feed weights (ISSUE_112).

    Read through `build_source_set_registry()` — the only load path that honours the
    `user_configs/` overlay, which is exactly the layer that disables a feed or retunes a gate per
    machine. Resolving it any other way would judge the corpus against a configuration that did not
    run.

    Every declared source is carried, not only the enabled ones: the corpus holds articles from
    feeds that have since been switched off, and their phantom hits are still what the detector
    acted on at the time.
    """
    sets: List[KeywordSet] = []
    for source_set in manager.build_source_set_registry().list_sets():
        detection = source_set.detection
        sets.append(KeywordSet(
            source_set_id=source_set.source_set_id,
            keywords=tuple(detection.keywords),
            keyword_source_weight=detection.keyword_source_weight,
            weights={source.source_id: source.weight for source in source_set.sources}))
    return sets


def _build_corpus_text(database_url: str, manager: AppConfigManager,
                       params: ReportParams) -> Any:
    return build_corpus_text_report(
        database_url, params.since, since_label=params.window_label or '7d',
        keyword_sets=_keyword_sets(manager),
        example_limit=manager.get_config().reports.corpus_text.examples)


def _build_detection_sweep(database_url: str, manager: AppConfigManager,
                           params: ReportParams) -> Any:
    """The detector replay, one report per source-set (ISSUE_106).

    **Belongs on the catalog, and the reason is the catalog's own rule.** Its CLI docstring used to
    say it was excluded for being heavy — a self-join over embeddings. Weight is not the criterion
    this module applies: `coverage` is absent because a cache miss inside it is a paid embedding
    call, and `_build_no_data` is present because it reads persisted envelopes and cannot spend.
    This builder opens one connection and runs SELECTs over the corpus — no LLM, no embedder, no
    write — so there is no path from a GET into a charge. Weight is bounded where the window ceiling
    already is, on the exposed surface, by `sample`.

    Returns a LIST, one entry per set, narrowed by `source_set_id`. The console has always swept
    every set by default; a route that answered for one would be a second program wearing the same
    name.
    """
    reports_config = manager.get_config().reports.detection_sweep
    similarities = tuple(sorted(params.options.get('similarities')
                                or reports_config.similarities, reverse=True))
    sample = params.options.get('sample') or reports_config.sample
    wanted = params.source_set_id
    reports = []
    # Through the registry factory, like `_build_breaking`: a per-machine `enabled: false` decides
    # which feeds contributed articles at all, and a sweep counting a parked feed would flatter a
    # neighbourhood it never joined.
    for source_set in manager.build_source_set_registry().list_sets():
        if wanted and source_set.source_set_id != wanted:
            continue
        detection = source_set.detection
        reports.append(build_detection_sweep_report(
            database_url, params.since, source_set_id=source_set.source_set_id,
            source_ids={source.source_id for source in source_set.active_sources()},
            window_minutes=detection.cluster_window_minutes,
            mid_cluster_size=detection.mid_cluster_size,
            high_cluster_size=detection.high_cluster_size,
            live_similarity=detection.cluster_similarity,
            since_label=params.window_label or '7d', sample=sample,
            similarities=similarities, normalizer=params.options.get('normalizer')))
    return reports


def _build_keyword_sweep(database_url: str, manager: AppConfigManager,
                         params: ReportParams) -> Any:
    """The vocabulary replay, one report per source set (ISSUE_121).

    On the catalog under the rule #120 pinned, and for the same reason `detection_sweep` is: it runs
    SELECTs over the corpus — no LLM, no embedder, no write — so no GET here can turn into spend.

    `_keyword_sets` is reused rather than re-derived, so this report, `corpus_text` and
    `detection_quality` cannot disagree about what the running vocabulary was. `terms` replaces that
    vocabulary for one call — the candidate list an operator is about to write into config — and its
    absence is what makes the same address answer "what is the configured list doing".

    Returns a LIST, one entry per set, narrowed by `source_set_id`: a route answering for one set by
    default would be a second program wearing this one's name.
    """
    supplied_terms = tuple(params.options.get('terms') or ())
    wanted = params.source_set_id
    reports = []
    for keyword_set in _keyword_sets(manager):
        if wanted and keyword_set.source_set_id != wanted:
            continue
        reports.append(build_keyword_sweep_report(
            database_url, params.since, keyword_set=keyword_set,
            terms=supplied_terms or None, since_label=params.window_label or '14d',
            normalizer=params.options.get('normalizer')))
    return reports


def _pipelines_by_source_set(manager: AppConfigManager) -> Dict[str, List[str]]:
    """Which pipelines read which source set, from the EFFECTIVE config.

    Through `build_pipeline_registry()` like `_eval_pipelines` above — the only load path that
    honours the `user_configs/` overlay, which is where a pipeline gets pointed at another set on
    one machine. A report that judged a set against the wrong pipelines' envelopes would be wrong
    in the direction nobody checks.
    """
    mapping: Dict[str, List[str]] = {}
    for pipeline in manager.build_pipeline_registry().list_pipelines():
        config = pipeline.get_config()
        mapping.setdefault(config.source_set, []).append(config.pipeline_id)
    return mapping


def _build_keyword_impact(database_url: str, manager: AppConfigManager,
                          params: ReportParams) -> Any:
    """What the shipped vocabulary did, one report per source set (ISSUE_124).

    Reads `articles` and `outcomes` — no LLM, no embedder, no write — so it belongs on the catalog
    under the rule #120 pinned, beside the sweep whose question it completes.

    `_keyword_sets` is reused for the same reason the sweep reuses it: the vocabulary and gate this
    report names must be the ones that ran. The pipelines come from the registry rather than from
    the report, because resolving config inside a report is what makes two surfaces disagree.

    Returns a LIST, one entry per set, narrowed by `source_set_id` — the shape every per-set report
    on this catalog already has.
    """
    wanted = params.source_set_id
    by_set = _pipelines_by_source_set(manager)
    reports = []
    for keyword_set in _keyword_sets(manager):
        if wanted and keyword_set.source_set_id != wanted:
            continue
        reports.append(build_keyword_impact_report(
            database_url, params.since, keyword_set=keyword_set,
            pipeline_ids=by_set.get(keyword_set.source_set_id, []),
            since_label=params.window_label or '30d'))
    return reports


def _build_generations(database_url: str, manager: AppConfigManager,
                       params: ReportParams) -> Any:
    """The activation timeline per stream (ISSUE_116).

    Reads `config_generations` and `outcomes` — no LLM, no embedder, no write — so it belongs on the
    catalog under the rule #120 pinned. No config is resolved here: the log already names the
    streams it recorded, and a report that filtered by the *currently configured* pipelines would
    hide the generations of a stream that has since been removed, which is precisely the history
    this table exists to keep.
    """
    return build_generations_report(database_url, params.since,
                                    pipeline_id=params.options.get('pipeline_id'),
                                    since_label=params.window_label or '30d')


def _build_detection_quality(database_url: str, manager: AppConfigManager,
                             params: ReportParams) -> Any:
    """What the detector flagged and on what evidence — read over the corpus columns (ISSUE_106).

    On the catalog for the same reason `no_data` is: it reads persisted columns and never touches
    the query-vector cache, so there is no path from a GET into a paid embedding call.

    The disabled sets are a *config* fact the corpus has no column for — the same shape as
    `source_health`'s disabled feeds. Without it an empty cluster row would read as a gap, when for
    `forex_news` it is a decision taken against a measurement.

    The vocabulary is the second such fact (migration 014): a term that never fired leaves no row,
    so "declared and silent" exists only in the comparison between config and corpus. `_keyword_sets`
    is reused rather than re-derived — one resolution, so this report and `corpus_text` cannot
    disagree about what the running vocabulary was.
    """
    disabled = [source_set.source_set_id
                for source_set in manager.build_source_set_registry().list_sets()
                if not source_set.detection.cluster_enabled]
    return build_detection_quality_report(
        database_url, params.since, since_label=params.window_label or '7d',
        example_limit=manager.get_config().reports.detection_quality.examples,
        disabled_sets=disabled, keyword_sets=_keyword_sets(manager))


def _build_retrieval_drift(database_url: str, manager: AppConfigManager,
                           params: ReportParams) -> Any:
    """Whether the evidence moved when the setup changed — read over persisted envelopes.

    On the catalog for the same reason `no_data` is: it reads `metadata.per_symbol_retrieval` from
    `outcomes` and never touches the corpus or the query-vector cache. The floor's own snapshot
    travels in that field, so a retune is visible in the archive rather than inferred from config
    history.
    """
    return build_retrieval_drift_report(
        database_url, params.since, since_label=params.window_label or '14d',
        min_passes=manager.get_config().reports.retrieval_drift.min_passes)


_CATALOG: Dict[str, ReportSpec] = {
    'source_health': ReportSpec(
        build=_build_source_health,
        defaults=lambda config: {'recent_problems': config.source_health.recent_problems},
        params=('recent_problems',),
        summary='Per-feed poll counts, success rate, flag and quarantine state, plus the recent '
                'problem log and any orphaned source ids. Rolling state, so no window.'),
    'source_latency': ReportSpec(
        build=_build_source_latency, params=('window',),
        defaults=lambda config: {'window': config.source_latency.window},
        summary='Per-source fetch latency (p50/p95/p99) and poll-series gaps, measured against the '
                'deadline each feed is actually judged by.'),
    'source_quarantine': ReportSpec(
        build=_build_source_quarantine, params=('window', 'source_id'), required=('source_id',),
        defaults=lambda config: {'window': config.source_quarantine.window},
        summary="One feed's quarantine episodes in the window, priced against its own poll cadence "
                '— which feeds fail repeatedly, and at which rung of the cool-off ladder.'),
    'mail_intake': ReportSpec(
        build=_build_mail_intake, params=('window',),
        defaults=lambda config: {'window': config.mail_intake.window},
        summary='What the e-mail sources took in per day: mails seen, accepted and refused by reason, '
                'the stories their extracts produced, and what the extracts cost.'),
    'story_matches': ReportSpec(
        build=_build_story_matches, params=('window', 'threshold'),
        defaults=lambda config: {'window': config.story_matches.window,
                                 'threshold': config.story_matches.threshold,
                                 'top_k': config.story_matches.top_k,
                                 'hours': config.story_matches.hours},
        summary='Every newsletter story of the window against the fast feeds: its nearest articles, '
                'which count as the same story at the threshold, how many hours the feeds had it first, '
                'and whether the engine cited it — inside a breaking episode or not. No spend.'),
    'mail_extract_quality': ReportSpec(
        build=_build_mail_extract_quality, params=('window',),
        defaults=lambda config: {'window': config.mail_extract_quality.window},
        summary='How well each newsletter format was extracted: stories per 1,000 words, the share of '
                'numbers found literally in the source, empty extracts, failures and cost.'),
    'source_quarantine_episode': ReportSpec(
        build=_build_quarantine_episode, params=('source_id', 'episode_start'),
        required=('source_id', 'episode_start'),
        summary='One quarantine episode with the poll-by-poll run-up that produced it.'),
    'breaking_timeline': ReportSpec(
        build=_build_breaking_timeline, params=('window', 'symbol'),
        defaults=lambda config: {'window': config.breaking_timeline.window},
        summary='The per-pass breaking on/off series behind the episode count, with the flip count '
                'next to it — optionally narrowed to one symbol.'),
    'corpus_text': ReportSpec(
        build=_build_corpus_text, params=('window',),
        defaults=lambda config: {'window': config.corpus_text.window},
        summary='Which text treatment produced the stored corpus, what carriers survive in each '
                'slice, how much the normaliser removed measured within each row, and the keyword '
                'hits that exist only inside markup.'),
    'prompt_drift': ReportSpec(
        build=_build_prompt_drift, params=('window',),
        defaults=lambda config: {'window': config.prompt_drift.window},
        summary='The urgency distribution per prompt version, per pipeline — confirm and hold-band '
                'shares, the hold/break ratio, and how concentrated the confirm band is. Never '
                'pooled across pipelines.'),
    'no_data': ReportSpec(
        build=_build_no_data, params=('window',),
        defaults=lambda config: {'window': config.perf.window},
        summary='Retrieval coverage per symbol: the share of mechanical no-data passes, how close '
                'the nearest article came to the relevance floor, and what the deep tier carried '
                'past the recency window. Read from the persisted envelopes — no corpus access, '
                'no paid call.'),
    'perf': ReportSpec(
        build=_build_perf, params=('window',),
        defaults=lambda config: {'window': config.perf.window},
        summary='Per-stage and per-call latency over the window — where a pass spends its time, '
                'and which API calls are the slow ones.'),
    'cost': ReportSpec(
        build=_build_cost, params=('window', 'windows', 'recent_passes'),
        defaults=lambda config: {'windows': config.cost.windows,
                                 'recent_passes': config.cost.recent_passes},
        finalize=_cost_window_supersedes_the_set,
        summary='Real spend per window from the billing log, against the configured credit, plus '
                'the cadence-driven projection. A `window` narrows the set to one.'),
    'breaking': ReportSpec(
        build=_build_breaking, params=('window',),
        defaults=lambda config: {'window': config.breaking.window},
        summary='Confirmed breaking episodes, the detection funnel, reaction times and the '
                'episodes-vs-stories measure over the window.'),
    'detection_sweep': ReportSpec(
        build=_build_detection_sweep,
        params=('window', 'sample', 'similarities', 'normalizer', 'source_set_id'),
        defaults=lambda config: {'window': config.detection_sweep.window,
                                 'sample': config.detection_sweep.sample,
                                 'similarities': config.detection_sweep.similarities},
        summary='What each candidate detector would have flagged, replayed from the stored corpus: '
                'near-duplicate articles, distinct feeds and lexical stories across a similarity '
                'grid. Read-only — no LLM, no embedding call.'),
    'keyword_sweep': ReportSpec(
        build=_build_keyword_sweep,
        params=('window', 'source_set_id', 'terms', 'normalizer'),
        defaults=lambda config: {'window': config.keyword_sweep.window},
        summary='What a vocabulary would flag, replayed over the stored corpus: hits and '
                'gate-clearing hits per term, the feeds they came from, and a zero reported as a '
                'finding (with the plural probed). Read-only — no LLM, no embedding call.'),
    'keyword_impact': ReportSpec(
        build=_build_keyword_impact,
        params=('window', 'source_set_id'),
        defaults=lambda config: {'window': config.keyword_impact.window},
        summary='What the shipped vocabulary actually did: per term, the flags it made, whether '
                'the envelope it woke cited the article, how long flag-to-envelope took and how '
                'that envelope\'s urgency compares with the scheduled passes around it.'),
    'generations': ReportSpec(
        build=_build_generations,
        params=('window', 'pipeline_id'),
        defaults=lambda config: {'window': config.generations.window},
        summary='Which configuration was live on which stream and for how long: one row per '
                'activation with the span it ran, what it produced in that span, and whether it '
                'was a boot, a reload or a rollback.'),
    'detection_quality': ReportSpec(
        build=_build_detection_quality, params=('window',),
        defaults=lambda config: {'window': config.detection_quality.window},
        summary='What the detector actually flagged and on what evidence: flags per path, the '
                'neighbourhood each cluster flag was made on, and the duplication ratio that '
                'separates cross-feed corroboration from one feed repeating itself.'),
    'retrieval_drift': ReportSpec(
        build=_build_retrieval_drift, params=('window',),
        defaults=lambda config: {'window': config.retrieval_drift.window},
        summary='Whether the evidence reaching the prompt moved when the setup changed — the '
                'retrieval funnel per pipeline, config fingerprint and weekday, so a deploy '
                'boundary is not read across a weekend.'),
}


def list_reports(config: Optional[ReportsConfig] = None) -> List[ReportListingEntry]:
    """Every report this engine can produce, ordered by name.

    `config` supplies the defaults each entry advertises — a listing that showed values other than
    the ones a call would actually use would be worse than showing none.
    """
    reports_config = config if config is not None else ReportsConfig()
    return [ReportListingEntry(name=name, summary=spec.summary, params=list(spec.params),
                               required=list(spec.required),
                               defaults=spec.defaults(reports_config))
            for name, spec in sorted(_CATALOG.items())]


def resolve(name: str, config: ReportsConfig,
            requested: Optional[Dict[str, Any]] = None) -> ResolvedReport:
    """Fold the configured defaults and the call's own values into one resolved set.

    One code path for both surfaces: a CLI flag and an HTTP query parameter are the same override
    through different doors, and both come back with their origin attached so the answer can say
    which value it used. A `window` is resolved to a concrete `since` here, so nothing downstream
    has to know how `7d` is spelled.
    """
    spec = get_spec(name)
    supplied = {key: value for key, value in (requested or {}).items() if value is not None}
    applied: Dict[str, AppliedParam] = {}
    options: Dict[str, Any] = {}

    for key, default in spec.defaults(config).items():
        if key in supplied:
            applied[key] = AppliedParam(value=supplied[key], source='request')
        else:
            applied[key] = AppliedParam(value=default, source='config')
        options[key] = applied[key].value

    # A parameter this report accepts but configures no default for — `cost`'s `window`, which
    # exists only to narrow the configured *set* and would be meaningless as a standing value.
    # Without this the override would be accepted by the route and then silently ignored, which is
    # the failure this whole provenance model exists to make impossible.
    for key in spec.params:
        if key in supplied and key not in applied:
            applied[key] = AppliedParam(value=supplied[key], source='request')
            options[key] = supplied[key]

    params = ReportParams(source_id=supplied.get('source_id'), symbol=supplied.get('symbol'),
                          episode_start=supplied.get('episode_start'),
                          source_set_id=supplied.get('source_set_id'), options=options)
    # The selectors have no configured default — they narrow one call or they are absent.
    for key in ('source_id', 'symbol', 'episode_start', 'source_set_id'):
        if key in supplied:
            applied[key] = AppliedParam(value=supplied[key], source='request')

    if spec.finalize is not None:
        spec.finalize(applied, options)

    window = options.get('window')
    if window is not None:
        params.since, params.window_label = parse_since(window)
    return ResolvedReport(params=params, applied=applied)


def get_spec(name: str) -> ReportSpec:
    """The spec for one report. Raises `KeyError` for an unknown name — the caller decides how that
    reads on its transport (a 404 over HTTP, an `argparse` error on a console)."""
    return _CATALOG[name]


def build_report(name: str, database_url: str, manager: AppConfigManager,
                 params: Optional[ReportParams] = None) -> Any:
    """Build one report. The single entry point both the API and the CLIs use."""
    return get_spec(name).build(database_url, manager, params or ReportParams())


def format_parameter_line(applied: Dict[str, AppliedParam]) -> str:
    """The console's provenance line — which values were used, and where each came from.

    The API echoes this in its `params` block; a terminal reader needs the same thing, because the
    question "why does my output differ from yours" has the same answer on both surfaces. Values
    from the configuration are marked, values from a flag are marked, and a bound that shortened one
    says so.
    """
    if not applied:
        return 'parameters: none'
    parts = []
    for key, param in applied.items():
        origin = 'flag' if param.source == 'request' else 'config'
        parts.append(f'{key}={param.value} ({origin}{", clamped" if param.clamped else ""})')
    return 'parameters: ' + ' · '.join(parts)
