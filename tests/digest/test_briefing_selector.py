"""The briefing's selection by rule — window, top stories, tags, links, episodes (the operator's briefing, step 2).

Pure functions, no database: the matcher's output and envelope rows are built by hand, with neutral names.
"""
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from finiexragengine.core.digest.briefing_selector import (
    collect_episodes,
    engine_tag,
    episode_line,
    free_link,
    mark_confirmed,
    previous_slot,
    select_tech,
    select_top,
)
from finiexragengine.types.config_types.briefing_types import BriefingConfig, BriefingSenderConfig
from finiexragengine.types.digest_types import AppCatch, StoryMatch, StoryNeighbour

UTC = timezone.utc
_SENT = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)


def _config(**overrides: object) -> BriefingConfig:
    values = dict(
        briefing_id='test', timezone='Europe/Berlin', weekdays=['mon', 'tue', 'wed', 'thu', 'fri', 'sat'],
        hour=6, minute=0, mail_source='inbox', engine_topics=['central_banks_rates'],
        pipelines=['stream_a'], stream_names={'stream_a': 'Stream A'}, unlinked_sources=['paywalled'],
        top_stories=2, tech_stories=1,
        senders=[BriefingSenderConfig(sender='daily@paper.test', name='Paper', priority=2),
                 BriefingSenderConfig(sender='wire@wire.test', name='Wire', priority=0),
                 BriefingSenderConfig(sender='coins@coins.test', name='Coins', on_engine_beat=True),
                 BriefingSenderConfig(sender='ai@ai.test', name='AI Letter', section='tech'),
                 BriefingSenderConfig(sender='week@wire.test', name='Wire Week', section='week_ahead')])
    values.update(overrides)
    return BriefingConfig(**values)


def _neighbour(article_id: str, similarity: float = 0.9, source_id: str = 'feed_a',
               catches: Optional[List[AppCatch]] = None) -> StoryNeighbour:
    return StoryNeighbour(article_id=article_id, source_id=source_id, title=article_id,
                          url=f'https://www.{source_id}.test/{article_id}', published_at=_SENT - timedelta(hours=8),
                          similarity=similarity, catches=list(catches or []))


def _match(headline: str, sender: str, matched: List[StoryNeighbour], topic: str = 'other',
           app: Optional[AppCatch] = None, sent_at: datetime = _SENT) -> StoryMatch:
    return StoryMatch(article_id=headline, sender=sender, subject='', headline=headline, sent_at=sent_at,
                      candidates=matched, matched=matched, app=app, facts=f'facts of {headline}', topic=topic)


# ── the window ───────────────────────────────────────────────────────────────

def test_the_window_starts_at_the_previous_slot_and_monday_covers_the_weekend():
    config = _config()
    monday_issue = datetime(2026, 11, 30, 5, 0, 20, tzinfo=UTC)           # Mon 06:00:20 in Berlin (CET)
    assert previous_slot(config, monday_issue) == datetime(2026, 11, 28, 5, 0, tzinfo=UTC)   # Saturday's slot
    tuesday_issue = datetime(2026, 12, 1, 5, 0, 5, tzinfo=UTC)
    assert previous_slot(config, tuesday_issue) == datetime(2026, 11, 30, 5, 0, tzinfo=UTC)
    afternoon_preview = datetime(2026, 12, 1, 13, 0, tzinfo=UTC)          # today's issue went out at 06:00
    assert previous_slot(config, afternoon_preview) == datetime(2026, 12, 1, 5, 0, tzinfo=UTC)


def test_the_slot_keeps_its_local_hour_across_daylight_saving():
    config = _config()
    summer = datetime(2026, 7, 7, 4, 0, 30, tzinfo=UTC)                   # Tue 06:00:30 CEST
    assert previous_slot(config, summer) == datetime(2026, 7, 6, 4, 0, tzinfo=UTC)


# ── the engine's tag and the link ────────────────────────────────────────────

def test_the_tag_names_an_episode_by_its_own_start_the_stream_and_the_lead():
    config = _config()
    catch = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT - timedelta(hours=6), is_breaking=True,
                     episode_id='e1', episode_start=_SENT - timedelta(hours=10))
    tag = engine_tag(_match('h', 'coins@coins.test', [], app=catch), True, config)
    # The episode's own opening time (Mon 20:00 CET), not the citing row's.
    assert tag == 'Engine: flagged Mon 20:00 · Stream A AAAUSD · 10 h before the newsletter'


def test_a_quiet_citation_after_the_newsletter_and_the_untagged_cases():
    config = _config()
    late = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT + timedelta(hours=2))
    assert engine_tag(_match('h', 'x', [], app=late), False, config).endswith('· after the newsletter')
    assert engine_tag(_match('h', 'x', []), True, config) == 'Engine: not flagged'
    # Off the engine's beat and no reaction: no tag at all — never "not its business".
    assert engine_tag(_match('h', 'x', []), False, config) == ''


def test_the_link_is_the_closest_free_web_article_never_a_paywalled_source_or_a_mail():
    config = _config()
    match = _match('h', 'x', [_neighbour('locked', 0.95, 'paywalled'), _neighbour('free', 0.8),
                              _neighbour('freer', 0.85)])
    assert free_link(match, config) == 'https://www.feed_a.test/freer'
    mail_only = _neighbour('m', 0.99)
    mail_only.url = 'mail://inbox/m@x#0'
    assert free_link(_match('h', 'x', [mail_only, _neighbour('locked', 0.9, 'paywalled')]), config) is None


# ── the top stories ──────────────────────────────────────────────────────────

def test_top_stories_rank_by_coverage_plus_priority_and_a_story_told_twice_counts_once():
    config = _config()
    paper = _match('Paper story', 'daily@paper.test', [_neighbour('a')])                      # 1 + 2
    wire = _match('Wire story', 'wire@wire.test', [_neighbour('b'), _neighbour('c')])         # 2 + 0
    same = _match('Wire retells paper', 'wire@wire.test', [_neighbour('a'), _neighbour('d'),
                                                           _neighbour('e')])                  # 3, shares 'a'
    tech = _match('AI story', 'ai@ai.test', [_neighbour('f')] * 5)
    week = _match('Week item', 'week@wire.test', [_neighbour('g')] * 5)
    unknown = _match('Stranger', 'someone@else.test', [_neighbour('h')] * 9)
    top, beat, caught = select_top([wire, same, paper, tech, week, unknown], config)
    # 'same' ranks first (3 + 0 = 3, ties broken by mail time), then 'paper' shares its article and is skipped.
    assert [item.headline for item in top] == ['Wire retells paper', 'Wire story']
    assert [item.source_name for item in top] == ['Wire', 'Wire']
    assert (beat, caught) == (0, 0)
    assert [item.headline for item in select_tech([tech, wire], config)] == ['AI story']


def test_the_beat_count_takes_the_topic_or_the_senders_flag():
    config = _config(top_stories=3)
    catch = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT - timedelta(hours=3))
    on_topic = _match('Rates', 'daily@paper.test', [_neighbour('a')], topic='central_banks_rates')
    coins = _match('Coin', 'coins@coins.test', [_neighbour('b')], app=catch)
    off_beat = _match('Culture', 'daily@paper.test', [_neighbour('c')], topic='other')
    top, beat, caught = select_top([on_topic, coins, off_beat], config)
    assert (len(top), beat, caught) == (3, 2, 1)
    tags = {item.headline: item.tag for item in top}
    assert tags['Rates'] == 'Engine: not flagged' and tags['Culture'] == ''
    assert tags['Coin'].startswith('Engine: cited')


# ── the episodes ─────────────────────────────────────────────────────────────

def _row(episode_id: Optional[str], start: Optional[str] = None, **fields: object) -> dict:
    row = {'symbol': 'AAAUSD', 'signal': 'BUY', 'sentiment_score': 0.7, 'urgency': 0.6,
           'breaking_episode_id': episode_id, 'breaking_episode_start': start,
           'sources': [{'title': 'What set it off', 'url': 'https://www.feed.test/first'}, {'title': 'second'}]}
    row.update(fields)
    return row


def test_an_episode_is_dated_by_its_own_start_and_one_that_opened_before_the_window_is_left_out():
    since, until = _SENT - timedelta(days=1), _SENT
    rows = [
        ('stream_a', {'result': [_row('stream_a:Q:2026-11-30T14:20:00Z', '2026-11-30T14:20:00Z')]}),
        # The same episode's later row: the first one read stands.
        ('stream_a', {'result': [_row('stream_a:Q:2026-11-30T14:20:00Z', '2026-11-30T14:20:00Z', signal='SELL')]}),
        # Opened before the window, still running inside it.
        ('stream_a', {'result': [_row('stream_a:Q:2026-11-29T09:00:00Z')]}),
        ('stream_b', {'result': [_row('stream_b:Q:2026-11-30T15:00:00Z')]}),          # not a configured stream
        ('stream_a', {'result': [_row(None), 'not a row']}),
    ]
    episodes = collect_episodes(rows, ['stream_a'], since, until)
    assert len(episodes) == 1
    episode = episodes[0]
    assert episode.started_at == datetime(2026, 11, 30, 14, 20, tzinfo=UTC)
    assert (episode.signal, episode.sentiment, episode.urgency, episode.sources) == ('BUY', 0.7, 0.6, 2)
    assert (episode.trigger_title, episode.trigger_url) == ('What set it off', 'https://www.feed.test/first')


def test_an_episode_cited_by_a_matched_article_is_confirmed_and_the_line_reads_in_local_notation():
    rows = [('stream_a', {'result': [_row('stream_a:Q:2026-11-30T14:20:00Z')]}),
            ('stream_a', {'result': [_row('stream_a:Q:2026-11-30T16:00:00Z', sentiment_score=-0.3)]})]
    episodes = collect_episodes(rows, ['stream_a'], _SENT - timedelta(days=1), _SENT)
    catch = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT, episode_id='stream_a:Q:2026-11-30T14:20:00Z')
    mark_confirmed(episodes, [_match('h', 'x', [_neighbour('a', catches=[catch])])])
    assert [episode.confirmed for episode in episodes] == [True, False]
    german = _config(labels={'weekdays': 'Mo Di Mi Do Fr Sa So', 'sentiment': 'Stimmung', 'decimal': ','})
    assert episode_line(episodes[1], german) == 'Mo 17:00 · Stream A · AAAUSD BUY · Stimmung -0,3 · urgency 0,6 · 2 sources'
