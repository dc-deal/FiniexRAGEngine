"""A briefing — a short issue composed from curated newsletters, matched to the feeds and the engine, written by
one structured call and sent by e-mail on a schedule.

One file per briefing, `briefings/<id>.json`, through the same three layers as pipelines and source sets: the
public directory holds a disabled template, the private layer holds a deployment's own briefing (which
newsletters, their priority, the labels, the prompt), and the machine's `user_configs/briefings/` adds what is
only that machine's — the recipients and the switch.
"""
from datetime import date
from typing import Dict, List, Literal

from pydantic import BaseModel, Field, model_validator

Weekday = Literal['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
# The daily issue, or the weekly edition: a look back on the week written as a dialogue of two correspondents.
BriefingFormat = Literal['daily', 'weekly']
SenderSection = Literal['top', 'tech', 'week_ahead']
ImageSection = Literal['top', 'tech', 'feeds', 'topics']        # 'topics': the weekly edition's
# The first version of each public instruction family that explains the markup fields. A deployment's own family
# is its own to keep in step.
MARKUP_SINCE: Dict[str, int] = {'briefing': 6}
# The first version of each public instruction family that writes as a persona (a mood and an outro).
PERSONA_SINCE: Dict[str, int] = {'briefing': 10}
# The first version of each public instruction family that writes with a second correspondent (a field report, an
# editorial of two, a scene, a mark per story).
CO_SINCE: Dict[str, int] = {'briefing': 11}
# The first version of each weekly instruction family that opens a topic with a summary and names its image subjects.
WEEKLY_LEAD_SINCE: Dict[str, int] = {'briefing_weekly': 3}
# The first version of each weekly instruction family that reads the later feed articles ('since then').
WEEKLY_SINCE_THEN_SINCE: Dict[str, int] = {'briefing_weekly': 5}
# The public instruction families and the format each writes. A deployment's own family is its own to keep in step.
FAMILY_FORMAT: Dict[str, str] = {'briefing': 'daily', 'briefing_weekly': 'weekly'}
# A template may name these fields and no others.
_TEMPLATE_FIELDS = {'name': 'N', 'place': 'P'}

DEFAULT_LABELS: Dict[str, str] = {
    'top': 'Top stories', 'more': 'Also worth a look', 'week_ahead': 'The week ahead', 'today': 'Today',
    'outcomes': 'What came of it', 'tech': 'Tech & AI', 'tech_more': 'More in tech',
    'feeds': 'From the feeds', 'feeds_note': 'The engine raised an alarm on these; no newsletter carried them.',
    'recognised': 'Engine: flagged', 'cited': 'Engine: cited', 'not_recognised': 'Engine: not flagged',
    'hours_before': 'h before the newsletter', 'after': 'after the newsletter', 'also_at': 'also at',
    'episode_since': 'episode open since {when}',
    'sentiment': 'sentiment', 'urgency': 'urgency', 'sources': 'sources',
    'legend': 'Engine: flagged = cited inside an engine alarm · cited = read, no alarm · not flagged = on its '
              'beat, no reaction',
    'footer': 'Matched at similarity {threshold} · free links only',
    'unwritten': 'Today\'s issue shows the newsletters\' own headlines and facts: the writing call did not answer.',
    'no_stories': 'No newsletter story arrived in this window - the mail intake may be stuck.',
    'weekdays': 'Mon Tue Wed Thu Fri Sat Sun',
    'weekday_names': 'Monday Tuesday Wednesday Thursday Friday Saturday Sunday',
    'months': 'January February March April May June July August September October November December',
    'date': '{weekday}, {day} {month}',
    'short_date': '{weekday} {day}/{month}',            # month as a number: 'Mon 30/11'
    'from_issue': 'from {source} of {date}',
    'decimal': '.',
    'image_credits': 'Images: Wikimedia Commons — {credits}',
    'week': 'The week',
    'off_record': 'Off the record',
    'new': 'new',                                       # a weekly story that came after the daily's last issue
    'since_then': 'Since then',                         # a later feed article a weekly topic told
    'research': '{name} checked the web',               # the second correspondent's web note under a weekly topic
}


class BriefingSenderConfig(BaseModel):
    """One newsletter the briefing reads, by its From address."""
    sender: str
    name: str                                   # how the issue names it
    section: SenderSection = 'top'              # which section its stories fill
    priority: int = 0                           # added to a story's coverage when the top stories are ranked
    on_engine_beat: bool = False                # every story of it is the engine's business (the check section)


class BriefingCoConfig(BaseModel):
    """A second correspondent beside the persona — another character of the same mascot set. On some days a short
    field report from where one story happens, handed over at the end of the intro; every day an editorial of two
    at the end, signed by both; a mark on every story naming who covers it. Off by default."""
    enabled: bool = False
    character: str = ''                             # the character's id in the set's index (`characters`)
    name: str = ''                                  # '' = the index's name for the character
    role: str = ''                                  # the line under the name ('' = none)
    card: str = ''                                  # the character card ('' = the index's card, in the set)
    # Field reports per week (Monday to Sunday in the briefing's zone), counted from the kept scheduled issues.
    field_reports_per_week: int = Field(default=3, ge=0, le=7)
    # Never two reports in issues running within a week: the report is closed when the week's previous scheduled
    # issue had one — three a week then fall on Monday, Wednesday and Friday rather than on its first three days.
    field_reports_apart: bool = False
    # Filled by code with {name} and {place}: the model never writes the handover, so the ritual stays the same.
    handover: str = '… and now over to {name}, who has just patched in from {place}.'
    report_label: str = '{name} · patched in from {place}'
    story_marks: bool = True                        # the correspondent's name leads each story's source line


class BriefingPersonaConfig(BaseModel):
    """A mascot that writes the issue. Its character card goes into the instruction; the answer names one emotion
    for the issue and may add a short outro; the renderer opens the issue with the mascot's byline — name, role and
    its round portrait for that emotion — and closes an outro with its signature: the sign-off portrait, name and
    role. The pictures and the card live in one directory with an `index.json` (`assets/mascot/`, a repository of
    its own cloned into the tree; the format in its `INDEX.md`). With a second correspondent (`co`) the editorial
    of two replaces the outro, and the persona may be shown in one of its `scenes` instead of at its desk."""
    enabled: bool = False
    name: str = ''                                  # the byline's and the signature's name ('' = the index's)
    role: str = ''                                  # the line under the name ('' = none)
    card: str = 'assets/mascot/PERSONA.md'          # the character card the instruction reads
    assets: str = 'assets/mascot'                   # index.json and the pictures
    # The portraits' shown diameters; each file is sent at twice that.
    picture_px: int = Field(default=76, ge=40, le=128)   # the byline's
    sign_off_px: int = Field(default=40, ge=24, le=96)   # the signature's
    pair_px: int = Field(default=200, ge=120, le=320)    # the width of the weekly edition's picture of the two
    # With a second correspondent: the scenes the persona may be shown in instead of its desk, each the moment of
    # its pictures in the set and when it fits — the instruction reads the description, the code picks the picture.
    scenes: Dict[str, str] = Field(default_factory=lambda: {
        'data-centre': 'a top story is about computing infrastructure: chips, data centres, cloud, an outage, '
                       'AI hardware'})
    scenes_per_week: int = Field(default=1, ge=0, le=7)
    co: BriefingCoConfig = Field(default_factory=BriefingCoConfig)

    @model_validator(mode='after')
    def _templates(self) -> 'BriefingPersonaConfig':
        for label, template in (('handover', self.co.handover), ('report_label', self.co.report_label)):
            try:
                template.format(**_TEMPLATE_FIELDS)
            except (KeyError, IndexError, ValueError) as exc:
                raise ValueError(f'persona.co.{label} may name only {{name}} and {{place}}: {exc!r}') from exc
        if self.co.enabled and not self.co.character:
            raise ValueError('persona.co needs a character (an id from the mascot set\'s index)')
        return self


class BriefingPersonalTopic(BaseModel):
    """A topic of everyday human life for the weekly edition's closing segment, turned to the correspondents' life
    as AIs. The hint is an idea for the writer, never a script; the picture is the id of a picture of the two
    together in the persona's set, shown above the segment ('' = the set's general off-the-record picture)."""
    topic: str
    hint: str = ''
    picture: str = ''


class BriefingSinceThenConfig(BaseModel):
    """'Since then' in the weekly edition: the feed articles that came after a story and are near it, for the second
    correspondent to tell what became of it. Found with the story's own embedding — no call, nothing spent. The
    code finds them; the writer tells a development or a reaction from a retelling or other news of the same
    company, and names the ones it used."""
    enabled: bool = False
    # How near a later article must be to its story (cosine similarity; a retelling is nearer than a follow-up).
    min_similarity: float = Field(default=0.55, ge=0.0, le=1.0)
    per_story: int = Field(default=3, ge=1, le=6)            # at most this many later articles per story
    # How long after a story the window opens: the hours before belong to the story's own telling.
    after_hours: int = Field(default=12, ge=0, le=72)


class BriefingResearchConfig(BaseModel):
    """The web research in the weekly edition: for each topic the second correspondent looks up what became of it
    and how people reacted, in one call with the provider's web search, after the topics are written. A paid call
    per topic (the searches are billed per call, their results as input tokens), so it is off until a deployment
    switches it on. Her note stands apart from the dialogue, whose facts come only from the engine's own data, and
    keeps only the sentences a returned citation carries."""
    enabled: bool = False
    model: str = ''                             # '' = the briefing's own model
    prompt_name: str = 'briefing_research'
    # v2: names only people in a public role and is given the topic's dialogue, so the note does not repeat it.
    prompt_version: int = Field(default=2, ge=1)
    # Asked of the provider per call; not a hard cap (three searches were measured under a cap of two), so the
    # census counts what ran.
    max_searches: int = Field(default=2, ge=1, le=5)
    context_size: Literal['low', 'medium', 'high'] = 'low'
    max_sentences: int = Field(default=3, ge=1, le=5)        # the note keeps at most this many cited sentences
    blocked_domains: List[str] = Field(default_factory=list)  # never searched ([] = no filter)


class BriefingWeeklyConfig(BaseModel):
    """The weekly edition (`format: weekly`): the week's most covered stories talked through by the persona and the
    second correspondent, a topic at a time, then a short personal segment "off the record". The window is the
    briefing's own schedule — a briefing on Saturdays covers the week since the Saturday before."""
    topics: int = Field(default=4, ge=1, le=8)              # at most this many topics; the model may write fewer
    # The daily briefing the edition follows: a story that arrived after its last issue is marked as new ('' = none).
    daily_briefing: str = ''
    # The closing segment's topics, taken in turn — the next after the one the last edition used ([] = no segment).
    personal_topics: List[BriefingPersonalTopic] = Field(default_factory=list)
    since_then: BriefingSinceThenConfig = Field(default_factory=BriefingSinceThenConfig)
    research: BriefingResearchConfig = Field(default_factory=BriefingResearchConfig)


class BriefingConfig(BaseModel):
    briefing_id: str
    enabled: bool = False
    title: str = 'Briefing'
    recipients: List[str] = Field(default_factory=list)       # the machine's: user_configs only
    # The schedule, in the briefing's own time zone — an issue at 06:00 stays at 06:00 across daylight saving.
    weekdays: List[Weekday] = Field(default_factory=lambda: ['mon', 'tue', 'wed', 'thu', 'fri'])
    hour: int = Field(default=6, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)
    timezone: str = 'UTC'
    # Days without an issue, in the briefing's own zone (a public holiday): nothing goes out on them, and the next
    # issue's window reaches back to the last slot that had one — Monday after a Friday off covers Thursday on.
    skip_dates: List[date] = Field(default_factory=list)
    mail_source: str = ''                       # the e-mail source whose stories are read (a mail.mailboxes key)
    senders: List[BriefingSenderConfig] = Field(default_factory=list)
    # Extract topics that are the engine's business — a story on them that no stream cited is "not recognised".
    engine_topics: List[str] = Field(default_factory=list)
    pipelines: List[str] = Field(default_factory=list)       # whose breaking episodes the check section reads
    stream_names: Dict[str, str] = Field(default_factory=dict)
    unlinked_sources: List[str] = Field(default_factory=list)  # never linked and never named (paywalled)
    # The story matcher: similarity at or above which a feed article is the same story. Declared, and best
    # calibrated by a judged sample on the deployment's own corpus.
    match_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    match_top_k: int = Field(default=3, ge=1, le=20)
    match_hours: int = Field(default=24, ge=1, le=168)
    top_stories: int = Field(default=5, ge=1, le=20)
    more_stories: int = Field(default=5, ge=0, le=20)          # the next ones down the ranking, one line each
    tech_stories: int = Field(default=2, ge=0, le=10)
    tech_more_stories: int = Field(default=0, ge=0, le=10)     # the next tech ones, one short line each
    week_ahead_items: int = Field(default=8, ge=0, le=30)
    # A week-ahead item's follow-up is a later story at or above this similarity — lower than `match_threshold` on
    # purpose: a preview and its outcome share a subject, not the story ('rate decision due Wednesday' against
    # 'central bank raises its key rate to 2.75 %' measured 0.585, the next unrelated story 0.257 — one pair,
    # declared, not calibrated).
    follow_up_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    # A story shown in an issue of the last `repeat_days` days is not shown again: a story alike to one of them at
    # `match_threshold` is left out of the ranking. A development of a story reads differently and stays in.
    # 0 = no memory across issues.
    repeat_days: int = Field(default=3, ge=0, le=14)
    check_episodes: int = Field(default=5, ge=0, le=20)
    model: str = 'gpt-6.1-terra'                 # gpt-5-mini until OpenAI shut it down on 2026-12-11
    prompt_name: str = 'briefing'
    prompt_version: int = Field(default=5, ge=1)
    max_words: int = Field(default=400, ge=50, le=2000)
    # The issue's colours: `auto` follows the mail client's dark mode where it honours one, `light` and `dark` are
    # fixed — `dark` works in every client, because its colours are written into the mail itself.
    theme: Literal['auto', 'light', 'dark'] = 'auto'
    # Bold key phrases and rule-bound images: the writing call marks one phrase per story and names who or what it
    # is about; the image is the company's logo, else the person's portrait, else a symbol (a coin's logo, a
    # country's flag), else none — from Wikidata and Wikimedia Commons only, cached on the machine. Off by default:
    # it needs an instruction that explains the two fields, and it makes requests to Wikimedia.
    markup: bool = False
    image_sections: List[ImageSection] = Field(default_factory=lambda: ['top', 'tech', 'feeds'])
    image_contact: str = ''                     # the machine's: a contact for Wikimedia's User-Agent ('' = none)
    image_cache_dir: str = 'data/briefings/image_cache'
    image_deadline_seconds: float = Field(default=120.0, ge=0.0, le=600.0)  # past it, the rest go without
    # Where each run leaves its issue and its state: `<output_dir>/<briefing_id>/` — the rendered HTML of every
    # issue and the date of the last one sent, so a restart inside the slot never sends twice.
    output_dir: str = 'data/briefings'
    # The instruction asks for `max_words`; the model counts loosely, so an issue is refused (written once more,
    # then not sent) only when its prose runs past this.
    refuse_over_words: int = Field(default=500, ge=50, le=3000)
    # Every fixed word the issue prints, so a deployment writes its issue in its own language. A deployment
    # names only the labels it changes; the rest keep these defaults.
    labels: Dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_LABELS))
    persona: BriefingPersonaConfig = Field(default_factory=BriefingPersonaConfig)
    format: BriefingFormat = 'daily'
    weekly: BriefingWeeklyConfig = Field(default_factory=BriefingWeeklyConfig)

    @model_validator(mode='after')
    def _complete(self) -> 'BriefingConfig':
        self.labels = {**DEFAULT_LABELS, **self.labels}
        if self.refuse_over_words < self.max_words:
            raise ValueError(f'refuse_over_words ({self.refuse_over_words}) is below max_words ({self.max_words})')
        # The contact travels in an HTTP header: one line, no control characters.
        if any(ord(char) < 32 or ord(char) == 127 for char in self.image_contact):
            raise ValueError('image_contact must be one line without control characters')
        since = MARKUP_SINCE.get(self.prompt_name)
        if self.markup and since is not None and self.prompt_version < since:
            raise ValueError(f'markup needs {self.prompt_name} v{since} or later (v{self.prompt_version} does not '
                             'explain the bold phrase and the image subjects)')
        since = PERSONA_SINCE.get(self.prompt_name)
        if self.persona.enabled and since is not None and self.prompt_version < since:
            raise ValueError(f'persona needs {self.prompt_name} v{since} or later (v{self.prompt_version} does '
                             'not ask for the mood and the outro)')
        if self.persona.co.enabled and not self.persona.enabled:
            raise ValueError('persona.co needs persona: the second correspondent writes beside the first')
        since = CO_SINCE.get(self.prompt_name)
        if self.persona.co.enabled and since is not None and self.prompt_version < since:
            raise ValueError(f'persona.co needs {self.prompt_name} v{since} or later (v{self.prompt_version} does '
                             'not ask for the field report, the editorial and the marks)')
        written_for = FAMILY_FORMAT.get(self.prompt_name)
        if written_for is not None and written_for != self.format:
            raise ValueError(f'the instruction family {self.prompt_name} writes the {written_for} format, not '
                             f'{self.format}')
        if self.format == 'weekly':
            if not (self.persona.enabled and self.persona.co.enabled):
                raise ValueError('the weekly edition is a dialogue of two: it needs persona and persona.co')
            if self.markup:
                raise ValueError('the weekly edition has no bold phrases: markup must be off (its pictures are '
                                 'image_sections "topics")')
            since = WEEKLY_LEAD_SINCE.get(self.prompt_name)
            if 'topics' in self.image_sections and since is not None and self.prompt_version < since:
                raise ValueError(f'a picture per topic needs {self.prompt_name} v{since} or later '
                                 f'(v{self.prompt_version} does not name the subjects)')
            since = WEEKLY_SINCE_THEN_SINCE.get(self.prompt_name)
            if self.weekly.since_then.enabled and since is not None and self.prompt_version < since:
                raise ValueError(f'weekly.since_then needs {self.prompt_name} v{since} or later '
                                 f'(v{self.prompt_version} does not read the later articles)')
        elif 'topics' in self.image_sections:
            raise ValueError('image_sections "topics" is the weekly edition\'s: a daily issue has no topics')
        return self

    @property
    def shows_images(self) -> bool:
        """Whether an issue looks pictures up: a daily with markup, a weekly edition with pictures per topic."""
        return self.markup or (self.format == 'weekly' and 'topics' in self.image_sections)
