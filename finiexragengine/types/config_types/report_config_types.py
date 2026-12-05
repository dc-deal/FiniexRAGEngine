"""Per-report configuration (ISSUE_104) — the defaults a call may override.

**The model, and it is the same for every report: config declares, the call overrides.** A window,
a cap or a window *set* is declared here; a CLI flag or an HTTP query parameter narrows it for one
invocation, and the answer says which of the two it used. Before this, the defaults were literals
inside the catalog — invisible to an operator and unreachable from `user_configs/`.

Three classes of parameter, because they are not interchangeable:

- **scope** (`window`, `windows`, and the per-call selectors like `symbol` or `source_id`) — what you
  are looking at. Overridable everywhere.
- **caps** (`recent_problems`, `recent_passes`) — how much you see. Overridable, and bounded on the
  HTTP path like the window is.
- **verdict thresholds** — what the report *calls* good or bad. Config only. A threshold that can be
  set per call means two people read the same report and see different verdicts without either
  knowing why; that is the reason the eval model and the prompt are pipeline-declared rather than
  chosen per request.

**What is deliberately NOT here.** A value the engine itself acts on stays where the engine reads it,
even when a report also uses it:

- `diagnostics.timeout_warn_ratio` — the latency report *and* the weekly report judge against it, so
  it is shared diagnostics policy, not one report's preference;
- `source_health.ladder_reset_hours` — the quarantine ladder itself runs on it. A copy under
  `reports.` would let the report price episodes against a ladder the engine never applied, which is
  precisely the shape of the two-groupings divergence ISSUE_82 removed.

The rule: a report's config object carries the report's own parameters and *reads* engine policy
from where the engine keeps it.
"""
from typing import List

from pydantic import BaseModel, Field


class SourceHealthReportConfig(BaseModel):
    """Rolling state, so no window — the store holds current health, not a series."""
    # Caps the CONSOLE's problem list only. The JSON payload carries the events the store holds;
    # this is how many of them a terminal renders before it stops being an overview.
    recent_problems: int = 10
    # The silence rule's span (ISSUE_107): a feed that polls successfully and has put NOTHING in
    # the corpus for this long is reported SILENT. A **verdict threshold** by the rule above, so
    # config-only and not a per-call parameter — two operators reading the same report must not
    # see different verdicts. Note what it is not: a window on the health rows, which stay
    # lifetime. It spans only the contribution half, and the report says so.
    silence_days: int = 7


class SourceLatencyReportConfig(BaseModel):
    window: str = '7d'


class SourceQuarantineReportConfig(BaseModel):
    # Wider than the others by default: a quarantine ladder is read over weeks, and a 7-day window
    # would hide exactly the recurrence the report exists to show.
    window: str = '30d'


class MailIntakeReportConfig(BaseModel):
    # A month: refusals are rare events, and a week would hide a sender that changed slowly.
    window: str = '30d'


class MailExtractQualityReportConfig(BaseModel):
    window: str = '30d'


class StoryMatchesReportConfig(BaseModel):
    """The story matcher's report (the operator's briefing, step 1)."""
    window: str = '14d'
    # Similarity (1 − cosine distance) at or above which a feed article counts as the same story. Declared,
    # not inferred: a judged sample fixes it, and until then the report says it is uncalibrated.
    threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    top_k: int = Field(default=3, ge=1, le=20)        # candidates per story — what a judge looks at
    hours: int = Field(default=24, ge=1, le=168)      # the window either side of the newsletter's sending time


class BreakingReportConfig(BaseModel):
    window: str = '7d'


class BreakingTimelineReportConfig(BaseModel):
    window: str = '7d'


class PromptDriftReportConfig(BaseModel):
    """Wider than the house default on purpose (ISSUE_110).

    This report's statement is a *comparison between prompt versions*, and 7 days at the current
    cadence often contains exactly one — a comparison whose default window shows nothing to compare
    against is the wrong default. 30 days spans the last three prompt generations.
    """
    window: str = '30d'
    # Below this many scored passes a weekday-matched cell is marked thin rather than dropped
    # (ISSUE_106). A **verdict threshold**, so config-only and never a call parameter — the same
    # rule as `retrieval_drift.min_passes`, whose section this one mirrors.
    min_scored: int = 40


class CorpusTextReportConfig(BaseModel):
    # Narrows the FLOW half only (what was fetched in the window). The census, the removal and the
    # phantom table are corpus-wide by nature — a text treatment is a property of the stored row,
    # not of a time slice — and the rendering says which is which, because two numbers under one
    # heading with different populations is the mistake this report exists to prevent elsewhere.
    window: str = '7d'
    # Phantom examples printed per feed. Enough to recognise the mechanism (a CDN filename, a slug
    # inside an <a href>), few enough that the table stays readable.
    examples: int = 3


class PerfReportConfig(BaseModel):
    window: str = '7d'


class CostReportConfig(BaseModel):
    """The one report whose scope is a *set* of windows rather than one.

    Its statement is the comparison — this week against this month against all-time — so the config
    declares the set. A per-call `window` replaces the set with that single window for that call,
    rather than appending a fourth nobody asked about.
    """
    windows: List[str] = Field(default_factory=lambda: ['7d', '30d', 'all'])
    # How many recent passes the spend prediction averages over.
    recent_passes: int = 20


class DetectionSweepReportConfig(BaseModel):
    """The replay grid (ISSUE_106) — a corpus read, so it belongs on the catalog like the rest.

    `similarities` is the grid the sweep walks, and the live value belongs in it: a grid whose first
    row is not the running configuration cannot show what changing it would buy. Declared here rather
    than as a literal so an operator can widen it without a code change.
    """
    window: str = '7d'
    # Seeds scored per source-set. The sample takes the MOST RECENT articles, so it also decides how
    # far back the window reaches in practice — 400 seeds covered 1.1 days of the crypto corpus on
    # 2026-09-01 while `--since 3d` was asked for, and the report says the span it actually got.
    sample: int = 400
    similarities: List[float] = Field(default_factory=lambda: [0.85, 0.75, 0.65, 0.55])


class RetrievalDriftReportConfig(BaseModel):
    """Did the evidence move when the setup changed — the retrieval-side sibling of `prompt_drift`.

    Two weeks by default, and the reason is the grouping: rows are keyed by weekday, so a shorter
    window cannot hold two of the same weekday and the report's central comparison has nothing to
    compare. A deploy almost always changes the weekday as well as the configuration, and reading
    across that difference is what produced two wrong diagnoses on 2026-09-01.
    """
    window: str = '14d'
    # Below this many symbol-passes a cell is marked thin rather than dropped — a verdict threshold,
    # so it is config-only and never a call parameter (same rule as `source_health.silence_days`):
    # a caller must not be able to make the same cell look solid or thin.
    min_passes: int = 40


class DetectionQualityReportConfig(BaseModel):
    """What the detector flagged and on what evidence (ISSUE_106) — the archive counterpart to
    `detection_sweep`'s replay.

    The sweep answers *what a setting would do* by re-scoring the corpus; this answers *what the
    running one did*, from the neighbourhood counts the detector recorded at flag time. Two
    questions, so two reports — and the pairing is the point: a replay cannot be wrong about the
    past, and a record cannot be wrong about the present.
    """
    window: str = '7d'
    # How many recent cluster flags are named. Titles, because the grid alone once said 0.65
    # "works" and only reading the headlines showed it firing on a daily template.
    examples: int = 5


class KeywordSweepReportConfig(BaseModel):
    """The vocabulary replay (ISSUE_121) — a corpus read, on the catalog like the rest.

    Wider than the 7d most reports default to, deliberately: a central-bank term fires around a
    scheduled decision, and a week can contain none of them. A fortnight is what makes the
    difference between "this term is wrong" and "its event has not happened yet" readable.
    """
    window: str = '14d'


class KeywordImpactReportConfig(BaseModel):
    """What the shipped vocabulary did (ISSUE_124) — flags joined to the envelopes they woke.

    A month rather than the sweep's fortnight: this report needs flags AND the envelopes that
    followed them, and the terms worth judging fire around scheduled decisions a few times a
    quarter. A window too short reads as "this term does nothing" for a term that simply had no
    event in it — the same confusion the sweep's plural probe exists to prevent.
    """
    window: str = '30d'


class GenerationsReportConfig(BaseModel):
    """The activation timeline (ISSUE_116) — a provenance read, on the catalog like the rest.

    A month, because the question it answers is asked about an archive window ("was this
    configuration alive throughout it"), and a deploy cadence of a few per week needs more than
    seven days before a timeline shows anything worth reading.
    """
    window: str = '30d'


class ReportsConfig(BaseModel):
    """One config object per report, keyed by the name the catalog and the API use."""
    source_health: SourceHealthReportConfig = Field(default_factory=SourceHealthReportConfig)
    source_latency: SourceLatencyReportConfig = Field(default_factory=SourceLatencyReportConfig)
    source_quarantine: SourceQuarantineReportConfig = Field(
        default_factory=SourceQuarantineReportConfig)
    breaking: BreakingReportConfig = Field(default_factory=BreakingReportConfig)
    mail_intake: MailIntakeReportConfig = Field(default_factory=MailIntakeReportConfig)
    mail_extract_quality: MailExtractQualityReportConfig = Field(
        default_factory=MailExtractQualityReportConfig)
    story_matches: StoryMatchesReportConfig = Field(default_factory=StoryMatchesReportConfig)
    breaking_timeline: BreakingTimelineReportConfig = Field(
        default_factory=BreakingTimelineReportConfig)
    prompt_drift: PromptDriftReportConfig = Field(default_factory=PromptDriftReportConfig)
    corpus_text: CorpusTextReportConfig = Field(default_factory=CorpusTextReportConfig)
    perf: PerfReportConfig = Field(default_factory=PerfReportConfig)
    cost: CostReportConfig = Field(default_factory=CostReportConfig)
    detection_sweep: DetectionSweepReportConfig = Field(
        default_factory=DetectionSweepReportConfig)
    retrieval_drift: RetrievalDriftReportConfig = Field(
        default_factory=RetrievalDriftReportConfig)
    detection_quality: DetectionQualityReportConfig = Field(
        default_factory=DetectionQualityReportConfig)
    keyword_sweep: KeywordSweepReportConfig = Field(default_factory=KeywordSweepReportConfig)
    keyword_impact: KeywordImpactReportConfig = Field(
        default_factory=KeywordImpactReportConfig)
    generations: GenerationsReportConfig = Field(default_factory=GenerationsReportConfig)
