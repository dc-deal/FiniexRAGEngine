"""What a briefing issue holds, chosen by rule — no model involved (the operator's briefing, step 2).

Pure functions over the story matcher's output, the episodes of the window and the briefing's configuration, so
every choice is testable without a database:

- **the window**: from the previous scheduled slot to now, in the briefing's own time zone — Monday's issue covers
  the weekend when Sunday has no slot;
- **the top stories**: the stories most feeds carried, a sender's priority added, one story per set of shared
  articles; each with the engine's tag — flagged in an episode, cited, not flagged, or nothing at all when the story
  is not the engine's business — and a link to a free article that carried it;
- **the episodes**: every breaking episode that opened in the window, with the article that set it off and the
  row's sentiment, urgency and evidence count; an episode is confirmed when a newsletter story's matched article
  was cited inside it.
"""
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from finiexragengine.core.digest.story_matcher import episode_start
from finiexragengine.types.config_types.briefing_types import BriefingConfig, BriefingSenderConfig
from finiexragengine.types.digest_types import BriefingEpisode, BriefingItem, StoryMatch

_WEEKDAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


def previous_slot(config: BriefingConfig, now: datetime) -> datetime:
    """The scheduled slot before `now` (a minute's grace, so a run at its own slot finds the one before it)."""
    zone = ZoneInfo(config.timezone)
    local = now.astimezone(zone)
    for days_back in range(0, 8):
        day = (local - timedelta(days=days_back)).date()
        slot = datetime(day.year, day.month, day.day, config.hour, config.minute, tzinfo=zone)
        if _WEEKDAYS[slot.weekday()] in config.weekdays and slot < local - timedelta(minutes=1):
            return slot
    return local - timedelta(days=1)


def site(url: str) -> str:
    return urlparse(url).netloc.removeprefix('www.')


def local_time(moment: datetime, config: BriefingConfig) -> str:
    """'Do 16:10' — the short weekday of the briefing's labels and the clock time in its zone."""
    local = moment.astimezone(ZoneInfo(config.timezone))
    names = config.labels['weekdays'].split()
    return f'{names[local.weekday()]} {local:%H:%M}'


def engine_tag(match: StoryMatch, on_beat: bool, config: BriefingConfig) -> str:
    """The engine's reaction as one line, or '' for a story that is not its business and drew none."""
    catch = match.app
    labels = config.labels
    if catch is None:
        return labels['not_recognised'] if on_beat else ''
    kind = labels['recognised'] if catch.episode_id else labels['cited']
    when = catch.episode_start if catch.episode_id and catch.episode_start else catch.at
    stream = config.stream_names.get(catch.pipeline_id, catch.pipeline_id)
    ahead = (match.sent_at - when).total_seconds() / 3600
    lead = f'{ahead:.0f} {labels["hours_before"]}' if ahead >= 1 else labels['after'] if ahead < 0 else ''
    return ' · '.join(part for part in (f'{kind} {local_time(when, config)}', f'{stream} {catch.symbol}', lead)
                      if part)


def free_link(match: StoryMatch, config: BriefingConfig) -> Optional[str]:
    """The best matched article a reader can open: a web address, from a source not declared paywalled."""
    for neighbour in sorted(match.matched, key=lambda n: -n.similarity):
        if neighbour.source_id not in config.unlinked_sources and neighbour.url.startswith('http'):
            return neighbour.url
    return None


def item(match: StoryMatch, sender: BriefingSenderConfig, config: BriefingConfig) -> BriefingItem:
    on_beat = sender.on_engine_beat or match.topic in config.engine_topics
    link = free_link(match, config)
    return BriefingItem(headline=match.headline, facts=match.facts, source_name=sender.name,
                        tag=engine_tag(match, on_beat, config), link=link, link_site=site(link) if link else '')


def _senders(config: BriefingConfig) -> Dict[str, BriefingSenderConfig]:
    return {entry.sender.lower(): entry for entry in config.senders}


def select_top(matches: Sequence[StoryMatch], config: BriefingConfig) -> Tuple[List[BriefingItem], int, int]:
    """The top stories, and how many of them are on the engine's beat and how many of those it flagged.

    Ranked by the feed articles that carried the story plus its sender's priority, then the earlier mail first.
    A story that shares a matched article with one already chosen is the same story told twice — skipped.
    """
    senders = _senders(config)
    ranked = sorted((m for m in matches if m.headline and senders.get(m.sender.lower(), None) is not None
                     and senders[m.sender.lower()].section == 'top'),
                    key=lambda m: (-(len(m.matched) + senders[m.sender.lower()].priority), m.sent_at))
    chosen: List[BriefingItem] = []
    used: Set[str] = set()
    headlines: Set[str] = set()
    beat, caught = 0, 0
    for match in ranked:
        ids = {neighbour.article_id for neighbour in match.matched}
        if ids & used or match.headline.lower() in headlines:
            continue
        sender = senders[match.sender.lower()]
        on_beat = sender.on_engine_beat or match.topic in config.engine_topics
        beat += on_beat
        caught += on_beat and match.app is not None
        chosen.append(item(match, sender, config))
        used |= ids
        headlines.add(match.headline.lower())
        if len(chosen) >= config.top_stories:
            break
    return chosen, beat, caught


def select_tech(matches: Sequence[StoryMatch], config: BriefingConfig) -> List[BriefingItem]:
    senders = _senders(config)
    tech = [m for m in matches if m.headline and senders.get(m.sender.lower()) is not None
            and senders[m.sender.lower()].section == 'tech']
    tech.sort(key=lambda m: (-len(m.matched), m.sent_at))
    return [item(m, senders[m.sender.lower()], config) for m in tech[:config.tech_stories]]


def _as_time(value: Any) -> Optional[datetime]:
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    return value if isinstance(value, datetime) else None


def collect_episodes(rows: Iterable[Tuple[str, Any]], pipelines: Sequence[str], since: datetime,
                     until: datetime) -> List[BriefingEpisode]:
    """Every episode that OPENED in `[since, until)` in the given pipelines, read off its first row: the opening
    time from the row (or the id), the first cited article as what set it off, the row's own numbers."""
    found: Dict[str, BriefingEpisode] = {}
    for pipeline_id, envelope in rows:
        if pipeline_id not in pipelines or not isinstance(envelope, dict):
            continue
        for row in envelope.get('result') or []:
            if not isinstance(row, dict):
                continue
            episode_id = row.get('breaking_episode_id')
            if not episode_id or episode_id in found:
                continue
            started = _as_time(row.get('breaking_episode_start')) or episode_start(episode_id)
            if started is None or not (since <= started < until):
                continue
            sources = [s for s in row.get('sources') or [] if isinstance(s, dict)]
            first = sources[0] if sources else {}
            score, urgency = row.get('sentiment_score'), row.get('urgency')
            found[episode_id] = BriefingEpisode(
                episode_id=episode_id, pipeline_id=pipeline_id, symbol=str(row.get('symbol') or ''),
                started_at=started, signal=row.get('signal'),
                sentiment=float(score) if isinstance(score, (int, float)) else None,
                urgency=float(urgency) if isinstance(urgency, (int, float)) else None,
                sources=len(sources), trigger_title=str(first.get('title') or ''),
                trigger_url=str(first.get('url') or ''))
    return sorted(found.values(), key=lambda episode: episode.started_at)


def mark_confirmed(episodes: Sequence[BriefingEpisode], matches: Sequence[StoryMatch]) -> None:
    """An episode is confirmed when a matched article of any newsletter story was cited inside it."""
    cited: Set[str] = {catch.episode_id for match in matches for neighbour in match.matched
                       for catch in neighbour.catches if catch.episode_id}
    for episode in episodes:
        episode.confirmed = episode.episode_id in cited


def episode_line(episode: BriefingEpisode, config: BriefingConfig) -> str:
    """'Do 16:10 · Krypto · SOLUSD BUY · Stimmung +0,7 · Dringlichkeit 0,6 · 10 Quellen' — the numbers in the
    briefing's own decimal notation when its labels are not English."""
    labels = config.labels
    comma = labels.get('decimal', '.')
    number = lambda value, signed: (f'{value:+.1f}' if signed else f'{value:.1f}').replace('.', comma)  # noqa: E731
    parts = [local_time(episode.started_at, config), config.stream_names.get(episode.pipeline_id, episode.pipeline_id),
             f'{episode.symbol} {episode.signal or ""}'.strip()]
    if episode.sentiment is not None:
        parts.append(f'{labels["sentiment"]} {number(episode.sentiment, True)}')
    if episode.urgency is not None:
        parts.append(f'{labels["urgency"]} {number(episode.urgency, False)}')
    parts.append(f'{episode.sources} {labels["sources"]}')
    return ' · '.join(parts)
