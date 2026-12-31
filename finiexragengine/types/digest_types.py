"""Story matching — a curated newsletter story, the corpus articles that carried it, and what the engine
did with them (the operator's briefing, step 1).

A newsletter story is late but confirmed: an editor chose it. Matched against the fast feeds it answers three
questions the engine cannot answer about itself — when a story first reached the corpus, whether a pipeline
cited it, and whether that citation came inside a breaking episode. These are the shapes that answer
travels in; the matcher (`core/digest/story_matcher.py`) fills them and the `story_matches` report renders
them.
"""
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict


@dataclass(frozen=True)
class AppCatch:
    """One envelope row that cited a matched article: which stream, which symbol, when, how loud.

    Args:
        pipeline_id: The stream that cited the article.
        symbol: The row's symbol.
        at: The envelope's timestamp — when the citation was published.
        urgency: The row's urgency (None on rows from before the field existed).
        is_breaking: The row's own breaking flag.
        episode_id: The breaking episode the row belongs to, if any.
        episode_start: That episode's opening time, from the row or parsed from the id.
    """
    pipeline_id: str
    symbol: str
    at: datetime
    urgency: Optional[float] = None
    is_breaking: bool = False
    episode_id: Optional[str] = None
    episode_start: Optional[datetime] = None


@dataclass
class StoryNeighbour:
    """A corpus article close to a story, within the story's time window, from the fast feeds.

    `similarity` is 1 − cosine distance between the two stored embeddings. `catches` are the envelope rows
    that cited this article, oldest first.
    """
    article_id: str
    source_id: str
    title: str
    url: str
    published_at: datetime
    similarity: float
    catches: List[AppCatch] = field(default_factory=list)
    summary: str = ''                # the article's summary — context the briefing's writer may draw on


@dataclass
class StoryMatch:
    """One newsletter story with its candidates and what they say.

    `candidates` are the nearest articles regardless of the threshold — what a judge looks at. `matched` are
    those at or above it. `first_seen` is the earliest matched article's publication time and `lead_hours`
    how many hours it came before the newsletter (positive = the feeds were earlier). `app` is the engine's
    first reaction among the matched articles: a row inside a breaking episode first, else the earliest
    citation, else None.
    """
    article_id: str
    sender: str
    subject: str
    headline: str
    sent_at: datetime
    candidates: List[StoryNeighbour] = field(default_factory=list)
    matched: List[StoryNeighbour] = field(default_factory=list)
    first_seen: Optional[datetime] = None
    lead_hours: Optional[float] = None
    app: Optional[AppCatch] = None
    facts: str = ''                              # the story's facts as extracted
    topic: str = ''                              # the extract's topic (closed list)


@dataclass
class StoryMatchReport:
    """The `story_matches` report: every newsletter story of a window, matched against the fast feeds."""
    since_label: str
    since: Optional[datetime] = None
    until: Optional[datetime] = None
    threshold: float = 0.0
    top_k: int = 0
    hours: int = 0
    mail_sources: List[str] = field(default_factory=list)
    feed_sources: int = 0
    envelopes_read: int = 0
    stories: List[StoryMatch] = field(default_factory=list)
    # Per sender: stories, matched, with an app reaction, median lead in hours.
    senders: List[Dict[str, object]] = field(default_factory=list)
    # True when migration 020 has not run on this database — an honest empty answer, not a crash.
    tables_missing: bool = False


@dataclass
class BriefingEpisode:
    """A breaking episode that opened in a briefing's window, with what set it off and how loud it was."""
    episode_id: str
    pipeline_id: str
    symbol: str
    started_at: datetime
    signal: Optional[str] = None
    sentiment: Optional[float] = None
    urgency: Optional[float] = None
    sources: int = 0
    trigger_title: str = ''
    trigger_url: str = ''
    trigger_article_id: str = ''
    trigger_summary: str = ''        # the summary of the article that set the alarm off, for 'From the feeds'
    confirmed: bool = False          # a matched article of a newsletter story was cited inside it


@dataclass
class BriefingItem:
    """One story as the issue shows it: its text for the writer, its source, the engine's tag and a link."""
    headline: str
    facts: str
    source_name: str
    tag: str = ''                    # empty off the engine's beat
    link: Optional[str] = None
    link_site: str = ''
    # The engine's reaction as a state, for the issue's colour: 'episode' (cited inside an episode), 'cited',
    # 'missed' (on its beat, no reaction) or 'off' (not its beat, no reaction).
    state: str = 'off'
    sent_at: Optional[datetime] = None   # when the (first) newsletter carrying it arrived
    # The summaries of the closest matched feed articles: more of the story for the writer, never a new fact
    # beyond what these sources say.
    context: List[str] = field(default_factory=list)
    article_id: str = ''             # the story's own article (its first telling): what later issues remember
    # The feed articles matched to it (every telling's): what it already shows, never a later development.
    matched_ids: List[str] = field(default_factory=list)


@dataclass
class FollowUp:
    """A story of the window that followed a week-ahead item: its text, and who said it when."""
    text: str
    source: str                      # '<newsletter> · <short date>', for the outcome line's attribution


@dataclass
class WeekAheadItem:
    """One dated item of the newest week-ahead newsletter, and the stories of the window that followed it."""
    headline: str
    facts: str
    follow_ups: List[FollowUp] = field(default_factory=list)


@dataclass
class BriefingSections:
    """The story sections of an issue, cut from one ranking per section with every story in exactly one of them:
    a story some top newsletter carried and the issue shows up top is never shown again among the tech stories."""
    top: List[BriefingItem] = field(default_factory=list)
    more: List[BriefingItem] = field(default_factory=list)
    tech: List[BriefingItem] = field(default_factory=list)
    tech_more: List[BriefingItem] = field(default_factory=list)
    beat_top: int = 0
    beat_caught: int = 0
    repeats: int = 0                 # stories left out because a recent issue showed them


@dataclass
class BriefingSelection:
    """Everything an issue holds before it is written — chosen by rule, no model involved."""
    since: datetime
    until: datetime
    stories: int = 0
    top: List[BriefingItem] = field(default_factory=list)
    more: List[BriefingItem] = field(default_factory=list)      # the next ones down the ranking
    tech: List[BriefingItem] = field(default_factory=list)
    tech_more: List[BriefingItem] = field(default_factory=list)  # the next tech ones, small print
    week_ahead: List[WeekAheadItem] = field(default_factory=list)
    week_ahead_fresh: bool = False
    week_ahead_source: str = ''      # the week-ahead newsletter's name
    week_ahead_sent: Optional[datetime] = None
    episodes: List[BriefingEpisode] = field(default_factory=list)
    unconfirmed: List[BriefingEpisode] = field(default_factory=list)
    beat_top: int = 0
    beat_caught: int = 0
    repeats: int = 0                 # stories left out because a recent issue showed them

    def numbered(self) -> List[BriefingItem]:
        """The top stories, then the tech ones, as one numbered list — how the weekly edition's writer reads them
        and how its topics refer to them."""
        return [*self.top, *self.tech]


class ImageSubject(BaseModel):
    """Who or what a story is about, as the writing call names it for its image: a person (a portrait), a product
    (its logo), a company (its logo) or a symbol (a coin's logo, a country's flag), by the name the English
    Wikipedia gives it. The kind is closed here, where the model produces it; the resolver ranks the kinds in that
    order and decides whether a free file exists."""
    model_config = ConfigDict(extra='forbid')

    kind: Literal['person', 'product', 'company', 'symbol']
    name: str


class WrittenItem(BaseModel):
    # `forbid` puts `additionalProperties: false` into the schema — strict structured output requires it.
    model_config = ConfigDict(extra='forbid')

    title: str
    text: str
    bold: str = ''                                  # the key phrase, copied from `text` ('' = none)
    images: List[ImageSubject] = []                 # image subjects in the rule's order ([] = none)
    by: str = ''                                    # who covers it: 'lead', 'co' ('' = no mark)


class IndexedItem(BaseModel):
    """A written item in the model's answer, carrying the index its story has in the data — the pairing is by
    that index, never by position, so a short answer loses one item instead of shifting every text."""
    model_config = ConfigDict(extra='forbid')

    index: int
    title: str
    text: str


class IndexedLine(BaseModel):
    model_config = ConfigDict(extra='forbid')

    index: int
    line: str


class MarkedItem(IndexedItem):
    """A written story with its markup — sent only to an instruction that explains it (`markup` on): the bold key
    phrase, and the image subjects in the rule's order (person, product, company, symbol)."""
    bold: str
    images: List[ImageSubject]


class WrittenOutcome(BaseModel):
    """What came of one week-ahead item: its date as the item gives it, the item, the result, and the follow-up's
    source label copied from the data — so a reader can trace every line to the issue and the report behind it."""
    model_config = ConfigDict(extra='forbid')

    date: str
    item: str
    result: str
    source: str


class BriefingText(BaseModel):
    """The writing call's answer: the prose of one issue, item for item in the selection's order."""
    model_config = ConfigDict(extra='forbid')

    intro: str
    top: List[WrittenItem]
    more: List[str]
    tech: List[WrittenItem]
    tech_more: List[str]
    week_ahead: List[str]
    feeds: List[WrittenItem] = []
    today: List[str]
    outcomes: List[WrittenOutcome]
    mood: str = ''                                  # the persona's emotion for the issue ('' = no persona)
    outro: str = ''                                 # the persona's closing lines ('' = none)
    # With a second correspondent: her field report (None = none today), the handover and the report's label as
    # code filled them, the editorial of two, and the persona's scene ('' = at its desk).
    field_report: Optional['FieldReport'] = None
    handover: str = ''
    report_label: str = ''
    editorial: List['EditorialLine'] = []
    scene: str = ''
    # The weekly edition: its topics as the code settled them, and the closing segment with the topic code chose.
    topics: List['WrittenTopic'] = []
    off_record: List['EditorialLine'] = []
    off_record_topic: str = ''
    # The week's stories no topic took (indices into `BriefingSelection.numbered()`, in the order they arrived),
    # listed under the topics, and the moment after which a story is new to the reader (None = none marked).
    also: List[int] = []
    late_since: Optional[datetime] = None


class BriefingAnswer(BaseModel):
    """The writing call's answer as the model returns it: every story item with its index. `complete_text` turns
    it into the `BriefingText` the renderer reads — aligned to the selection, a missing item filled from its own
    headline and facts."""
    model_config = ConfigDict(extra='forbid')

    intro: str
    top: List[IndexedItem]
    more: List[IndexedLine]
    tech: List[IndexedItem]
    tech_more: List[IndexedLine]
    feeds: List[IndexedItem]
    week_ahead: List[str]
    today: List[str]
    outcomes: List[WrittenOutcome]


class MarkedBriefingAnswer(BriefingAnswer):
    """The answer with markup on the written stories. A model of its own, so the schema an older instruction
    receives never asks for fields it does not explain."""
    top: List[MarkedItem]
    tech: List[MarkedItem]
    feeds: List[MarkedItem]


# The mascot's emotions — the closed list its pictures are filed under (`assets/mascot/index.json`).
MascotEmotion = Literal['joy', 'playful', 'confident', 'grateful', 'amused', 'calm', 'pensive', 'determined',
                        'unsure', 'serious']


class PersonaBriefingAnswer(BriefingAnswer):
    """The answer written as a persona: one emotion for the issue, and closing lines when a story invites them."""
    mood: MascotEmotion
    outro: str


class PersonaMarkedBriefingAnswer(MarkedBriefingAnswer):
    """The persona's answer with markup on the written stories."""
    mood: MascotEmotion
    outro: str


# Who covers a story, who speaks a line of the editorial: the persona ('lead') or the second correspondent ('co').
CoSpeaker = Literal['lead', 'co']
ReportSection = Literal['top', 'tech', 'feeds']


class CoItem(IndexedItem):
    """A written story with the correspondent who covers it — a mark, never a voice in its text."""
    by: CoSpeaker


class CoMarkedItem(MarkedItem):
    """A written story with its markup and the correspondent who covers it."""
    by: CoSpeaker


class FieldReport(BaseModel):
    """The second correspondent's field report on one story: the story by its section and index, the place she
    patches in to, her emotion for it and one to three sentences of her view, from that story's facts only."""
    model_config = ConfigDict(extra='forbid')

    section: ReportSection
    index: int
    place: str
    mood: MascotEmotion
    text: str


class EditorialLine(BaseModel):
    """One line of the editorial of two at the end of the issue."""
    model_config = ConfigDict(extra='forbid')

    speaker: CoSpeaker
    text: str


class CoBriefingAnswer(BriefingAnswer):
    """The persona's answer with a second correspondent: a mark per written story, her field report when the data
    opens one and a story has a place that matters, the editorial of two (it replaces the outro), and the persona's
    scene from the data's open scenes ('' = none)."""
    top: List[CoItem]
    tech: List[CoItem]
    feeds: List[CoItem]
    mood: MascotEmotion
    field_report: Optional[FieldReport]
    editorial: List[EditorialLine]
    scene: str


class CoMarkedBriefingAnswer(MarkedBriefingAnswer):
    """The answer with a second correspondent and markup on the written stories."""
    top: List[CoMarkedItem]
    tech: List[CoMarkedItem]
    feeds: List[CoMarkedItem]
    mood: MascotEmotion
    field_report: Optional[FieldReport]
    editorial: List[EditorialLine]
    scene: str


class WeeklyTopic(BaseModel):
    """One topic of the weekly edition as the model returns it: a headline, the stories it covers (by their index
    in the data's one numbered list) and the dialogue about them."""
    model_config = ConfigDict(extra='forbid')

    title: str
    stories: List[int]
    lines: List[EditorialLine]


class LedWeeklyTopic(WeeklyTopic):
    """A topic from a weekly instruction that leads it (from `briefing_weekly` v3): a neutral summary of what the
    report was, spoken by no one, and who or what the topic is about for its picture."""
    summary: str
    images: List[ImageSubject] = []                 # image subjects in the rule's order ([] = none)


class WeeklyAnswer(BaseModel):
    """The weekly edition's answer: the persona's opening, the edition's emotion, the topics talked through, and
    the closing segment off the record ([] when the data names no personal topic)."""
    model_config = ConfigDict(extra='forbid')

    intro: str
    mood: MascotEmotion
    topics: List[WeeklyTopic]
    off_record: List[EditorialLine]


class LedWeeklyAnswer(WeeklyAnswer):
    """The weekly answer whose topics carry a summary and image subjects (from `briefing_weekly` v3)."""
    topics: List[LedWeeklyTopic]  # type: ignore[assignment]


class FollowedWeeklyTopic(LedWeeklyTopic):
    """A led topic that also names what the second correspondent told of what became of it (from `briefing_weekly`
    v5): the numbers of the later feed articles she used, from its stories' `since_then` ([] = none)."""
    since_then: List[int] = []


class FollowedWeeklyAnswer(LedWeeklyAnswer):
    """The weekly answer whose topics name the later articles they told (from `briefing_weekly` v5)."""
    topics: List[FollowedWeeklyTopic]  # type: ignore[assignment]


class ResearchSource(BaseModel):
    """A web source the second correspondent's note cites: its address (tracking parameters removed), its site and
    the title the provider gave."""
    model_config = ConfigDict(extra='forbid')

    url: str
    site: str
    title: str = ''


class ResearchNote(BaseModel):
    """What the second correspondent found on the web about a weekly topic: only the sentences a returned citation
    carries, and the sources they cite."""
    model_config = ConfigDict(extra='forbid')

    sentences: List[str]
    sources: List[ResearchSource]


class SinceThenLink(BaseModel):
    """A later feed article a topic told, as the renderer shows it: its headline, its site, when it was published,
    and its address ('' when its source is never linked)."""
    model_config = ConfigDict(extra='forbid')

    title: str
    site: str
    published_at: datetime
    url: str = ''


class WrittenTopic(BaseModel):
    """A topic as the renderer reads it: the stories are valid indices into `BriefingSelection.numbered()`, each
    story in one topic only, and the dialogue has no empty line; from v3 the summary that opens it (within the code's
    limit) and the subjects its picture is looked up by."""
    model_config = ConfigDict(extra='forbid')

    title: str
    stories: List[int]
    lines: List[EditorialLine]
    summary: str = ''
    images: List[ImageSubject] = []
    since_then: List[SinceThenLink] = []          # what became of it, from the feeds (v5; [] = none told)
    research: Optional[ResearchNote] = None       # what the web said since (None = not looked up, or nothing)


@dataclass(frozen=True)
class StoryImage:
    """A story's image as the resolver found it: the subject that won, its Wikidata item and Commons file, the
    credit the issue prints, and the baked tile on disk.

    Args:
        kind: 'person', 'product', 'company' or 'symbol' — the rule step that found a file.
        subject: The name the writing call gave.
        item: The Wikidata item, e.g. 'Q182477'.
        commons: The Commons file name, e.g. 'NVIDIA logo.svg'.
        licence: The file's short licence name, as Commons states it.
        artist: The file's author as plain text ('' when none is stated).
        tile: The subject's own baked tile (a PNG) in the image cache.
        raw: The thumbnail it was baked from, kept for a split tile.
    """
    kind: str
    subject: str
    item: str
    commons: str
    licence: str
    artist: str
    tile: Path
    raw: Path


@dataclass(frozen=True)
class StoryTile:
    """What one story shows: a single subject's tile, or a split tile of its first two (the higher rank top left).

    Args:
        path: The baked PNG.
        width: Its display width, CSS pixels.
        height: Its display height.
        alt: The alternative text — the subjects' names.
        images: The subjects it shows, each credited in the footer.
    """
    path: Path
    width: int
    height: int
    alt: str
    images: Tuple[StoryImage, ...]


@dataclass(frozen=True)
class CommonsFile:
    """A free file the resolver found for a subject: its Wikidata item, the Commons file, its credit, and the
    thumbnail's bytes as Commons scaled them."""
    item: str
    commons: str
    licence: str
    artist: str
    data: bytes


@dataclass(frozen=True)
class InlineImage:
    """An image carried inside a mail (`multipart/related`), referred to from the HTML as `cid:<cid>`."""
    cid: str
    data: bytes
    subtype: str = 'png'


@dataclass(frozen=True)
class MascotPicture:
    """One of the mascot's pictures as the issue shows it — a round portrait, or the sticker of two — inline
    (`cid:`), at its shown size."""
    image: InlineImage
    width: int
    height: int
    alt: str
    asset_id: str


@dataclass(frozen=True)
class MascotShown:
    """The mascot in one issue: its byline above the intro (name, role, the portrait for the issue's emotion, or
    its scene) and its signature under the outro or the editorial (the sign-off portrait, name, role). With a second
    correspondent: her portrait beside it on a field-report day, her signature beside its own under the editorial,
    and her colour for the report's bar. In the weekly edition: the picture of the two above the closing segment."""
    intro: Optional[MascotPicture] = None
    outro: Optional[MascotPicture] = None
    name: str = ''
    role: str = ''
    co_name: str = ''
    co_role: str = ''
    co_report: Optional[MascotPicture] = None
    co_outro: Optional[MascotPicture] = None
    co_colour: str = ''
    pair: Optional[MascotPicture] = None


@dataclass
class CoCensus:
    """What the second correspondent did in one run: the report (its place, picture, how many this week with it,
    the cap, whether the CLI forced it open), the editorial, the persona's scene, the marks, and what was dropped."""
    report_place: str = ''
    report_picture: str = ''
    reports_week: int = 0            # this week's field reports, this one included
    reports_cap: int = 0
    forced: bool = False
    apart: bool = False              # closed because the last issue of the week had one (`field_reports_apart`)
    editorial_lines: int = 0
    editorial_words: int = 0
    scene: str = ''
    scene_picture: str = ''
    marks: Dict[str, int] = field(default_factory=dict)     # by name: stories marked
    dropped: List[str] = field(default_factory=list)        # 'report (closed)', 'scene (no fitting picture)', …


@dataclass
class ImageCensus:
    """One run of the image stage: subjects looked up, answered from the cache, fetched, and what went wrong."""
    lookups: int = 0
    cache_hits: int = 0
    fetched: int = 0
    requests: int = 0
    splits: int = 0                  # stories that show two subjects
    notes: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class CoWindow:
    """What the second correspondent may do in one issue, counted by code before the call: whether her field report
    is open, and the persona's open scenes with when each fits ({} = closed). The instruction reads both — and the
    lines both of them wrote in the last issues (`recent`: kind 'editorial' or 'report', speaker, text), so a turn of
    phrase does not become a formula."""
    report: bool
    scenes: Dict[str, str]
    recent: List[Dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class WeeklyWindow:
    """What the weekly edition's writer reads besides the stories, settled by code before the call: the most
    topics, the moment after which a story is new to the reader (the daily's last issue; None = none marked) and
    the closing segment's topic and hint ('' = no segment)."""
    topics: int
    late_since: Optional[datetime] = None
    topic: str = ''
    hint: str = ''
    # The feed articles that came after the week's stories, numbered across the edition ([] = none looked for).
    since_then: List['SinceThenCandidate'] = field(default_factory=list)


@dataclass(frozen=True)
class SinceThenCandidate:
    """A feed article that came after one of the week's stories and is near it — a development of the story, a
    reaction to it, a retelling or merely news of the same company: the writer tells which, the code only finds it.
    `n` numbers it across the edition, `story` is the story's index in `BriefingSelection.numbered()`."""
    n: int
    story: int
    article_id: str
    title: str
    source_id: str
    url: str
    published_at: datetime
    similarity: float
    summary: str = ''                # the article's own summary, for the writer


@dataclass
class WeeklyCensus:
    """What one weekly edition held: its topics and their stories (the late ones among them), the stories listed
    under them (and their late ones), the dialogue's length, the closing segment and its picture, and what the code
    dropped."""
    topics: int = 0
    stories: int = 0
    late: int = 0
    also: int = 0
    also_late: int = 0
    lines: int = 0
    words: int = 0
    summaries: int = 0                  # the topics opened by a summary (from v3)
    summary_words: int = 0
    # 'Since then' (v5): whether it was looked for, the later articles found, for how many of how many stories,
    # and those the topics told (in how many topics).
    since_looked: bool = False
    since_found: int = 0
    since_stories: int = 0
    since_of: int = 0
    since_told: int = 0
    since_topics: int = 0
    # The web research: whether it ran, the topics asked, those with a note, the searches billed, the sentences
    # dropped for want of a citation, the calls that failed and what it all cost.
    research_looked: bool = False
    research_topics: int = 0
    research_found: int = 0
    research_searches: int = 0
    research_dropped: int = 0
    research_failed: int = 0
    research_usd: float = 0.0
    personal_topic: str = ''
    off_record_lines: int = 0
    pair_picture: str = ''              # the picture of the two above the segment ('' = none)
    dropped: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class WrittenBriefing:
    """One writing call: its validated answer and what it cost."""
    answer: Union[BriefingAnswer, WeeklyAnswer]
    prompt_tokens: int
    completion_tokens: int
    usd: Optional[float]
    served_model: str = ''


@dataclass
class BriefingIssue:
    subject: str
    html: str
    text: str
    words: int
    images: List[InlineImage] = field(default_factory=list)   # the tiles the HTML refers to by `cid:`
    bold: int = 0                    # written stories whose bold phrase was found in their text
    marked: int = 0                  # written stories that could carry one (markup on)


@dataclass
class BriefingRunResult:
    """One run's census — rendered whether or not anything went out."""
    briefing_id: str
    slot: str
    stories: int = 0
    top: int = 0
    more: int = 0
    tech: int = 0
    tech_more: int = 0
    week_ahead: int = 0
    week_ahead_fresh: bool = False
    followed_up: int = 0             # week-ahead items with at least one follow-up
    repeats: int = 0                 # stories left out: shown in an issue of the last `repeat_days` days
    episodes: int = 0
    unconfirmed: int = 0
    beat_top: int = 0                # top stories on the engine's beat
    beat_caught: int = 0             # of those, the ones the engine cited
    words: int = 0                   # the prose the model wrote
    usd: Optional[float] = None
    marked: int = 0                  # written stories that could carry markup (markup on)
    bold: int = 0                    # of those, the ones with a bold phrase found in their text
    images: int = 0                  # of those in `image_sections`, the ones with an image
    image_slots: int = 0             # the stories in `image_sections`
    image_census: Optional[ImageCensus] = None
    mood: str = ''                   # the persona's emotion, and the picture it showed
    mood_picture: str = ''
    outro_words: int = 0
    co: Optional[CoCensus] = None    # the second correspondent, when one is configured
    weekly: Optional[WeeklyCensus] = None   # the weekly edition's topics and segment
    sent: int = 0
    refused: List[str] = field(default_factory=list)
    error: Optional[str] = None
    unsent: int = 0                  # recipients a failed send did not reach
    skipped: Optional[str] = None
    fallbacks: int = 0               # items shown with their own headline and facts: the answer had no text for them
    notes: List[str] = field(default_factory=list)   # what went wrong on the way, though the issue went out
    preview: Optional[str] = None    # the rendered issue on disk
    timings_ms: Dict[str, int] = field(default_factory=dict)
