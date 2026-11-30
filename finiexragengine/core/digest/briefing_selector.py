"""What a briefing issue holds, chosen by rule — no model involved (the operator's briefing, step 2).

Pure functions over the story matcher's output, the episodes of the window and the briefing's configuration, so
every choice is testable without a database:

- **the window**: from the previous scheduled slot to now, in the briefing's own time zone — Monday's issue covers
  the weekend when Sunday has no slot;
- **the top stories**: the stories most feeds carried, a sender's priority added. Two newsletter stories are one
  story when they share a matched feed article or are themselves alike at the match threshold — its tellings are
  merged, not dropped: the feeds of all of them, the engine's first reaction to any of them, and on the engine's
  beat when any telling is. Each with the engine's tag — flagged in an episode, cited, not flagged, or nothing at
  all when the story is not the engine's business — and a link to a free article that carried it;
- **the episodes**: every breaking episode that opened in the window, with the article that set it off and the
  row's sentiment, urgency and evidence count; an episode is confirmed when a newsletter story's matched article
  was cited inside it.
"""
import math
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from finiexragengine.core.digest.story_matcher import episode_start, first_reaction
from finiexragengine.types.config_types.briefing_types import BriefingConfig, BriefingSenderConfig
from finiexragengine.types.digest_types import BriefingEpisode, BriefingItem, StoryMatch, StoryNeighbour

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


def short_date(moment: datetime, config: BriefingConfig) -> str:
    """'Mo 30.11.' — the briefing's short date label, in its zone."""
    local = moment.astimezone(ZoneInfo(config.timezone))
    return config.labels['short_date'].format(weekday=config.labels['weekdays'].split()[local.weekday()],
                                              day=local.day, month=local.month)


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


def item(match: StoryMatch, sender: BriefingSenderConfig, config: BriefingConfig,
         on_beat: Optional[bool] = None) -> BriefingItem:
    if on_beat is None:
        on_beat = sender.on_engine_beat or match.topic in config.engine_topics
    link = free_link(match, config)
    catch = match.app
    state = ('episode' if catch.episode_id else 'cited') if catch is not None else ('missed' if on_beat else 'off')
    return BriefingItem(headline=match.headline, facts=match.facts, source_name=sender.name,
                        tag=engine_tag(match, on_beat, config), link=link, link_site=site(link) if link else '',
                        state=state, sent_at=match.sent_at)


def _senders(config: BriefingConfig) -> Dict[str, BriefingSenderConfig]:
    return {entry.sender.lower(): entry for entry in config.senders}


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def group_tellings(matches: Sequence[StoryMatch], embeddings: Dict[str, Sequence[float]],
                   threshold: float) -> List[List[StoryMatch]]:
    """Newsletter stories that tell one story, grouped: two are one when they share a matched feed article, or when
    their own embeddings are alike at the threshold (a telling the feeds did not carry shares no article with
    anything). Groups keep the input order of their first telling."""
    parent = list(range(len(matches)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    ids = [{neighbour.article_id for neighbour in match.matched} for match in matches]
    for i in range(len(matches)):
        for j in range(i + 1, len(matches)):
            if root(i) == root(j):
                continue
            first, second = embeddings.get(matches[i].article_id), embeddings.get(matches[j].article_id)
            if ids[i] & ids[j] or (first is not None and second is not None
                                   and cosine(first, second) >= threshold):
                parent[root(j)] = root(i)
    groups: Dict[int, List[StoryMatch]] = {}
    for index, match in enumerate(matches):
        groups.setdefault(root(index), []).append(match)
    return list(groups.values())


def _merged(tellings: Sequence[StoryMatch], senders: Dict[str, BriefingSenderConfig],
            config: BriefingConfig) -> Tuple[StoryMatch, BriefingSenderConfig, bool]:
    """One story out of its tellings: told in the words of the highest-priority newsletter (the earliest on a tie),
    carried by the feeds of all of them, dated from the first newsletter that had it, reacted to when any telling's
    articles were cited, and on the engine's beat when any telling is."""
    teller = min(tellings, key=lambda m: (-senders[m.sender.lower()].priority, m.sent_at))
    union: Dict[str, StoryNeighbour] = {}
    for telling in tellings:
        for neighbour in telling.matched:
            held = union.get(neighbour.article_id)
            if held is None or neighbour.similarity > held.similarity:
                union[neighbour.article_id] = neighbour
    matched = list(union.values())
    story = replace(teller, matched=matched, app=first_reaction(matched),
                    sent_at=min(telling.sent_at for telling in tellings))
    on_beat = any(senders[t.sender.lower()].on_engine_beat or t.topic in config.engine_topics for t in tellings)
    return story, senders[teller.sender.lower()], on_beat


def _ranked(matches: Sequence[StoryMatch], config: BriefingConfig,
            embeddings: Optional[Dict[str, Sequence[float]]],
            section: str = 'top') -> List[Tuple[StoryMatch, BriefingSenderConfig, bool]]:
    """Every story of a section, its tellings merged, ranked by the feed articles that carried it plus its
    newsletter's priority, the earlier story first on a tie; a story whose headline repeats one ranked higher is
    left out."""
    senders = _senders(config)
    candidates = [m for m in matches if m.headline and senders.get(m.sender.lower()) is not None
                  and senders[m.sender.lower()].section == section]
    stories = [_merged(group, senders, config)
               for group in group_tellings(candidates, embeddings or {}, config.match_threshold)]
    stories.sort(key=lambda entry: (-(len(entry[0].matched) + entry[1].priority), entry[0].sent_at))
    ranked: List[Tuple[StoryMatch, BriefingSenderConfig, bool]] = []
    headlines: Set[str] = set()
    for story, sender, on_beat in stories:
        if story.headline.lower() not in headlines:
            ranked.append((story, sender, on_beat))
            headlines.add(story.headline.lower())
    return ranked


def select_top(matches: Sequence[StoryMatch], config: BriefingConfig,
               embeddings: Optional[Dict[str, Sequence[float]]] = None) -> Tuple[List[BriefingItem], int, int]:
    """The top stories, and how many of them are on the engine's beat and how many of those it flagged.

    The tellings of one story are merged first (`group_tellings`, `_merged`), then ranked (`_ranked`).
    """
    chosen: List[BriefingItem] = []
    beat, caught = 0, 0
    for story, sender, on_beat in _ranked(matches, config, embeddings)[:config.top_stories]:
        beat += on_beat
        caught += on_beat and story.app is not None
        chosen.append(item(story, sender, config, on_beat))
    return chosen, beat, caught


def select_more(matches: Sequence[StoryMatch], config: BriefingConfig,
                embeddings: Optional[Dict[str, Sequence[float]]] = None) -> List[BriefingItem]:
    """The stories ranked right below the top ones — a second cut of the same ranking, one line each in the issue,
    with its source, the engine's tag and a free link like a top story."""
    ranked = _ranked(matches, config, embeddings)[config.top_stories:config.top_stories + config.more_stories]
    return [item(story, sender, config, on_beat) for story, sender, on_beat in ranked]


def select_tech(matches: Sequence[StoryMatch], config: BriefingConfig,
                embeddings: Optional[Dict[str, Sequence[float]]] = None) -> List[BriefingItem]:
    """The tech stories: the same ranking over the tech section's newsletters."""
    ranked = _ranked(matches, config, embeddings, 'tech')[:config.tech_stories]
    return [item(story, sender, config, on_beat) for story, sender, on_beat in ranked]


def select_tech_more(matches: Sequence[StoryMatch], config: BriefingConfig,
                     embeddings: Optional[Dict[str, Sequence[float]]] = None) -> List[BriefingItem]:
    """The tech stories ranked right below those — one short line each, in small print."""
    first = config.tech_stories
    ranked = _ranked(matches, config, embeddings, 'tech')[first:first + config.tech_more_stories]
    return [item(story, sender, config, on_beat) for story, sender, on_beat in ranked]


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
