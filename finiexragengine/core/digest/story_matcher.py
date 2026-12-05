"""The story matcher — a curated newsletter story against the fast feeds and the engine's own reactions
(the operator's briefing, step 1).

A newsletter is late but confirmed: an editor chose the story. The fast feeds are early but unfiltered, and
the engine cites what it retrieves from them. Matching the one to the other answers three questions the
engine cannot answer about itself: when a confirmed story first reached the corpus, whether a pipeline cited
it, and whether that citation came inside a breaking episode.

**Anchored, not clustered.** News aggregators group a whole corpus into stories by embedding similarity
inside a time window. Clustering the whole corpus is the part a 2026-09-07 measurement found weak here (no
similarity setting produced cross-feed corroboration for a set), so the matcher never clusters: the curated
story is the centre, and only its own nearest neighbours are looked up — by the embedding the story already
carries as an article, within a window around its sending time, among the fast feeds only.

**No spend.** Stories are stored as articles with their embeddings (`core/mail/story_articles.py`), every
feed article has one, and the engine's citations are in the envelopes' `sources[]`. Nothing is embedded
again; one vector query per story and one day-by-day walk over the envelopes.
"""
import statistics
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

import psycopg

from finiexragengine.core.mail.mail_store import MailStore
from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.exceptions.ragengine_errors import VectorStoreError
from finiexragengine.types.article_types import EmbeddedArticle
from finiexragengine.types.config_types.source_set_types import SourceSetConfig
from finiexragengine.types.digest_types import AppCatch, StoryMatch, StoryNeighbour

_MAIL_SCHEME = 'mail://'
_OUTCOMES = 'outcomes'
_CONNECT_TIMEOUT_SECONDS = 5
# An episode id ends in its opening time, `%Y-%m-%dT%H:%M:%SZ` — twenty characters (`breaking_episode.py`).
_EPISODE_STAMP_CHARS = 20


def mail_message_id(url: str) -> Optional[str]:
    """The Message-ID inside a story's `mail://<source>/<message-id>#<index>` locator, or None.

    The source id holds no slash, so everything after the first one up to the last `#` is the Message-ID —
    which may itself contain a slash or a `#`.
    """
    if not url.startswith(_MAIL_SCHEME):
        return None
    _source, _, tail = url[len(_MAIL_SCHEME):].partition('/')
    message_id, separator, _index = tail.rpartition('#')
    if not separator or not message_id:
        return None
    return message_id


def latest_versions(stories: Sequence[EmbeddedArticle]) -> List[EmbeddedArticle]:
    """One article per story: a re-extraction stores its version under the same `mail://` locator with a new
    id, and the newest by fetch time is the one that stands. Oldest story first."""
    newest: Dict[str, EmbeddedArticle] = {}
    for item in stories:
        held = newest.get(item.article.url)
        if held is None or item.article.fetched_at > held.article.fetched_at:
            newest[item.article.url] = item
    return sorted(newest.values(), key=lambda item: (item.article.published_at, item.article.url))


def _as_time(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    return None


def episode_start(episode_id: str) -> Optional[datetime]:
    """The opening time an episode id ends with, or None for an id of another shape."""
    return _as_time(episode_id[-_EPISODE_STAMP_CHARS:]) if len(episode_id) >= _EPISODE_STAMP_CHARS else None


def collect_catches(rows: Iterable[Tuple[str, Any]], wanted: Set[str]) -> Dict[str, List[AppCatch]]:
    """Walk persisted envelopes and keep, per wanted article id, every row that cited it, oldest first.

    The DB-free core. Walked in Python like `source_contribution_report.collect_citations`: an envelope's
    `result` is a list of per-symbol payloads, each with its own `sources[]`. Only the wanted ids are kept,
    so a two-week walk holds a few hundred catches rather than the envelopes. A malformed row or an older
    shape without article ids is skipped, never fatal.
    """
    catches: Dict[str, List[AppCatch]] = {}
    for pipeline_id, envelope in rows:
        if not isinstance(envelope, dict):
            continue
        at = _as_time(envelope.get('timestamp'))
        if at is None:
            continue
        for result in envelope.get('result') or []:
            if not isinstance(result, dict):
                continue
            hits = [source.get('article_id') for source in result.get('sources') or []
                    if isinstance(source, dict) and source.get('article_id') in wanted]
            if not hits:
                continue
            episode_id = result.get('breaking_episode_id') or None
            urgency = result.get('urgency')
            catch = AppCatch(
                pipeline_id=pipeline_id, symbol=str(result.get('symbol') or ''), at=at,
                urgency=float(urgency) if isinstance(urgency, (int, float)) else None,
                is_breaking=bool(result.get('is_breaking')), episode_id=episode_id,
                episode_start=_as_time(result.get('breaking_episode_start'))
                or (episode_start(episode_id) if episode_id else None))
            for article_id in hits:
                catches.setdefault(article_id, []).append(catch)
    for found in catches.values():
        found.sort(key=lambda catch: catch.at)
    return catches


def first_reaction(neighbours: Sequence[StoryNeighbour]) -> Optional[AppCatch]:
    """The engine's first reaction to a story: the earliest citation inside a breaking episode, else the
    earliest citation at all, else None. An episode outranks an earlier quiet citation because the question
    the briefing asks is "did the app flag it", not "did it read it"."""
    catches = [catch for neighbour in neighbours for catch in neighbour.catches]
    in_episode = [catch for catch in catches if catch.episode_id]
    pool = in_episode or catches
    return min(pool, key=lambda catch: catch.at) if pool else None


def summarise(story: EmbeddedArticle, sender: str, subject: str, candidates: List[StoryNeighbour],
              threshold: float) -> StoryMatch:
    """One story's verdict at a threshold: which candidates count as the same story, when the feeds had it
    first, how many hours ahead of the newsletter that was, and the engine's first reaction."""
    matched = [neighbour for neighbour in candidates if neighbour.similarity >= threshold]
    first_seen = min((neighbour.published_at for neighbour in matched), default=None)
    sent_at = story.article.published_at
    lead = round((sent_at - first_seen).total_seconds() / 3600, 1) if first_seen else None
    return StoryMatch(article_id=story.article.article_id, sender=sender, subject=subject,
                      headline=story.article.title, sent_at=sent_at, candidates=candidates,
                      matched=matched, first_seen=first_seen, lead_hours=lead,
                      app=first_reaction(matched))


def sender_rows(matches: Sequence[StoryMatch]) -> List[Dict[str, object]]:
    """Per sender: stories, matched, with an app reaction, and the median lead in hours of the matched."""
    grouped: Dict[str, List[StoryMatch]] = {}
    for match in matches:
        grouped.setdefault(match.sender, []).append(match)
    rows: List[Dict[str, object]] = []
    for sender, items in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        leads = [item.lead_hours for item in items if item.lead_hours is not None]
        rows.append({'sender': sender, 'stories': len(items),
                     'matched': sum(1 for item in items if item.matched),
                     'with_app': sum(1 for item in items if item.app is not None),
                     'median_lead_hours': round(statistics.median(leads), 1) if leads else None})
    return rows


def split_sources(source_sets: Iterable[SourceSetConfig]) -> Tuple[List[str], List[str]]:
    """(e-mail sources, feeds) among the enabled sources of every set. The e-mail sources are the curated side;
    every other enabled source — the pipelines' feeds and the collect sets alike — is the fast side, because the
    question is when a story reached the corpus at all, not whether one pipeline reads it."""
    mail_ids: Set[str] = set()
    feed_ids: Set[str] = set()
    for source_set in source_sets:
        for source in source_set.sources:
            if source.enabled:
                (mail_ids if source.type == 'email' else feed_ids).add(source.source_id)
    return sorted(mail_ids), sorted(feed_ids)


def envelope_rows(database_url: str, since: datetime, until: datetime) -> Iterator[Tuple[str, Any]]:
    """Persisted envelopes in `[since, until)`, one UTC day per read — the export's lesson (2026-11-14): a
    window read whole holds every envelope of it in memory at once."""
    day = since
    while day < until:
        end = min(day + timedelta(days=1), until)
        try:
            with psycopg.connect(database_url, connect_timeout=_CONNECT_TIMEOUT_SECONDS) as conn, \
                    conn.cursor() as cur:
                cur.execute(f'SELECT pipeline_id, envelope FROM {_OUTCOMES} '
                            "WHERE ts >= %s AND ts < %s AND status <> 'error' ORDER BY ts, id",
                            (day, end))
                rows = cur.fetchall()
        except psycopg.Error as exc:
            raise VectorStoreError(f'story matcher: envelope read failed: {exc}') from exc
        yield from rows
        day = end


class StoryMatcher:
    """Matches every newsletter story of a window against the fast feeds and the engine's reactions."""

    def __init__(self, database_url: str, store: PgVectorStore,
                 mail_store: Optional[MailStore] = None) -> None:
        self._database_url = database_url
        self._store = store
        self._mail = mail_store or MailStore(database_url)
        self.envelopes_read = 0

    def match(self, mail_source_ids: Sequence[str], feed_source_ids: Sequence[str],
              since: datetime, until: datetime, *, threshold: float, top_k: int,
              hours: int) -> List[StoryMatch]:
        """Every story sent in `[since, until)`, oldest first, with its `top_k` nearest feed articles
        published within `hours` either side of its sending time, and the rows that cited them."""
        stories = latest_versions(self._store.articles_between(mail_source_ids, since, until))
        window = timedelta(hours=hours)
        index = self._mail.message_index(since - window, until + window)
        topics = self._mail.story_topics(since - window, until + window)
        feeds = list(feed_source_ids)
        found: List[Tuple[EmbeddedArticle, List[StoryNeighbour]]] = []
        for story in stories:
            sent_at = story.article.published_at
            hits = self._store.query(story.embedding, top_k, since=sent_at - window,
                                     until=sent_at + window, only_source_ids=feeds)
            found.append((story, [StoryNeighbour(
                article_id=hit.article.article_id, source_id=hit.article.source_id,
                title=hit.article.title, url=hit.article.url, published_at=hit.article.published_at,
                similarity=round(1.0 - hit.distance, 4), summary=hit.article.summary or '') for hit in hits]))

        wanted = {neighbour.article_id for _story, neighbours in found for neighbour in neighbours}
        catches: Dict[str, List[AppCatch]] = {}
        if wanted:
            catches = collect_catches(self._counted(envelope_rows(
                self._database_url, since - window, until + window)), wanted)
        matches: List[StoryMatch] = []
        for story, neighbours in found:
            for neighbour in neighbours:
                neighbour.catches = catches.get(neighbour.article_id, [])
            sender, subject = index.get(mail_message_id(story.article.url) or '', ('unknown', ''))
            match = summarise(story, sender, subject, neighbours, threshold)
            match.facts = story.article.summary
            match.topic = topics.get(story.article.url, '')
            matches.append(match)
        return matches

    def _counted(self, rows: Iterator[Tuple[str, Any]]) -> Iterator[Tuple[str, Any]]:
        for row in rows:
            self.envelopes_read += 1
            yield row
