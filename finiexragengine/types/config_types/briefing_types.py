"""A briefing — a short issue composed from curated newsletters, matched to the feeds and the engine, written by
one structured call and sent by e-mail on a schedule.

One file per briefing, `briefings/<id>.json`, through the same three layers as pipelines and source sets: the
public directory holds a disabled template, the private layer holds a deployment's own briefing (which
newsletters, their priority, the labels, the prompt), and the machine's `user_configs/briefings/` adds what is
only that machine's — the recipients and the switch.
"""
from typing import Dict, List, Literal

from pydantic import BaseModel, Field, model_validator

Weekday = Literal['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
SenderSection = Literal['top', 'tech', 'week_ahead']

DEFAULT_LABELS: Dict[str, str] = {
    'top': 'Top stories', 'more': 'Also worth a look', 'week_ahead': 'The week ahead', 'today': 'Today',
    'outcomes': 'What came of it', 'tech': 'Tech & AI', 'tech_more': 'More in tech', 'check': 'Engine check',
    'recognised': 'Engine: flagged', 'cited': 'Engine: cited', 'not_recognised': 'Engine: not flagged',
    'hours_before': 'h before the newsletter', 'after': 'after the newsletter', 'also_at': 'also at',
    'episode_since': 'episode open since {when}',
    'unconfirmed': 'Engine alarms no newsletter carried, with the news that set them off:',
    'all_confirmed': 'All {episodes} episodes were carried by a newsletter.',
    'unwritten': 'Today\'s issue shows the newsletters\' own headlines and facts: the writing call did not answer.',
    'no_stories': 'No newsletter story arrived in this window - the mail intake may be stuck.',
    'check_note': 'The count sums the engine tags above. The real check is the list below it: engine alarms '
                  'that no newsletter carried, which appear nowhere else in the issue.',
    'legend': '\U0001F7E2 engine episode · \U0001F7E1 cited by the engine · \U0001F534 on its beat, not flagged · '
              '\u26AA not its beat',
    'sentiment': 'sentiment', 'urgency': 'urgency', 'sources': 'sources',
    'check_line': '{caught} of {beat} top stories on its beat were flagged · {episodes} episodes in all',
    'footer': 'Matched at similarity {threshold} · free links only',
    'weekdays': 'Mon Tue Wed Thu Fri Sat Sun',
    'weekday_names': 'Monday Tuesday Wednesday Thursday Friday Saturday Sunday',
    'months': 'January February March April May June July August September October November December',
    'date': '{weekday}, {day} {month}',
    'short_date': '{weekday} {day}/{month}',            # month as a number: 'Mon 30/11'
    'from_issue': 'from {source} of {date}',
    'decimal': '.', 'quote_open': '“', 'quote_close': '”',
}


class BriefingSenderConfig(BaseModel):
    """One newsletter the briefing reads, by its From address."""
    sender: str
    name: str                                   # how the issue names it
    section: SenderSection = 'top'              # which section its stories fill
    priority: int = 0                           # added to a story's coverage when the top stories are ranked
    on_engine_beat: bool = False                # every story of it is the engine's business (the check section)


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
    check_episodes: int = Field(default=5, ge=0, le=20)
    model: str = 'gpt-5-mini'
    prompt_name: str = 'briefing'
    prompt_version: int = Field(default=4, ge=1)
    max_words: int = Field(default=400, ge=50, le=2000)
    # Where each run leaves its issue and its state: `<output_dir>/<briefing_id>/` — the rendered HTML of every
    # issue and the date of the last one sent, so a restart inside the slot never sends twice.
    output_dir: str = 'data/briefings'
    # The instruction asks for `max_words`; the model counts loosely, so an issue is refused (written once more,
    # then not sent) only when its prose runs past this.
    refuse_over_words: int = Field(default=500, ge=50, le=3000)
    # Every fixed word the issue prints, so a deployment writes its issue in its own language. A deployment
    # names only the labels it changes; the rest keep these defaults.
    labels: Dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_LABELS))

    @model_validator(mode='after')
    def _complete(self) -> 'BriefingConfig':
        self.labels = {**DEFAULT_LABELS, **self.labels}
        if self.refuse_over_words < self.max_words:
            raise ValueError(f'refuse_over_words ({self.refuse_over_words}) is below max_words ({self.max_words})')
        return self
