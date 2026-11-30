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
from typing import Dict, List, Optional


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
