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
    is_day_off,
    mark_confirmed,
    previous_slot,
    select_more,
    select_sections,
    select_tech,
    select_tech_more,
    select_top,
    story_context,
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


def test_a_day_off_has_no_slot_and_the_issue_after_it_reaches_back_over_it():
    """Christmas Day and New Year's Day off (`skip_dates`): the issue that follows covers the holiday too."""
    config = _config(weekdays=['mon', 'tue', 'wed', 'thu', 'fri'], skip_dates=['2026-12-25', '2027-01-01'])
    after_christmas = datetime(2026, 12, 28, 5, 0, 20, tzinfo=UTC)          # Mon 06:00:20 CET
    assert previous_slot(config, after_christmas) == datetime(2026, 12, 24, 5, 0, tzinfo=UTC)   # Thursday's slot
    after_new_year = datetime(2027, 1, 4, 5, 0, 20, tzinfo=UTC)
    assert previous_slot(config, after_new_year) == datetime(2026, 12, 31, 5, 0, tzinfo=UTC)
    assert previous_slot(_config(weekdays=['mon', 'tue', 'wed', 'thu', 'fri']), after_christmas) == \
        datetime(2026, 12, 25, 5, 0, tzinfo=UTC)                            # without the day off
    # The day off is the briefing's local date: 00:30 in Berlin on the 25th is already off, 23:00 the day before not.
    assert is_day_off(config, datetime(2026, 12, 24, 23, 30, tzinfo=UTC))
    assert not is_day_off(config, datetime(2026, 12, 24, 22, 0, tzinfo=UTC))
    assert not is_day_off(_config(), datetime(2026, 12, 25, 5, 0, tzinfo=UTC))


def test_the_slot_keeps_its_local_hour_across_daylight_saving():
    config = _config()
    summer = datetime(2026, 7, 7, 4, 0, 30, tzinfo=UTC)                   # Tue 06:00:30 CEST
    assert previous_slot(config, summer) == datetime(2026, 7, 6, 4, 0, tzinfo=UTC)


# ── the engine's tag and the link ────────────────────────────────────────────

def test_the_tag_is_dated_by_the_citation_and_names_a_long_open_episode_as_context():
    """2 December: a story read '59 h before the newsletter' because the tag took the start of an episode that
    had been open since Sunday; the article came a day later. The reaction is the citing row."""
    config = _config()
    catch = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT - timedelta(hours=6), is_breaking=True,
                     episode_id='e1', episode_start=_SENT - timedelta(hours=10))
    tag = engine_tag(_match('h', 'coins@coins.test', [], app=catch), True, config)
    assert tag == 'Engine: flagged Tue 00:00 (episode open since Mon 20:00) · Stream A AAAUSD · 6 h before the newsletter'
    fresh = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT - timedelta(hours=6), episode_id='e1',
                     episode_start=_SENT - timedelta(hours=6, minutes=30))
    assert '(episode open since' not in engine_tag(_match('h', 'x', [], app=fresh), True, config)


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

def test_top_stories_rank_by_coverage_plus_priority_and_the_tellings_of_one_story_merge():
    config = _config()
    paper = _match('Paper story', 'daily@paper.test', [_neighbour('a')])
    wire = _match('Wire story', 'wire@wire.test', [_neighbour('b'), _neighbour('c')])                 # 2 + 0
    same = _match('Wire retells paper', 'wire@wire.test', [_neighbour('a'), _neighbour('d'),
                                                           _neighbour('e')])                          # shares 'a'
    tech = _match('AI story', 'ai@ai.test', [_neighbour('f')] * 5)
    week = _match('Week item', 'week@wire.test', [_neighbour('g')] * 5)
    unknown = _match('Stranger', 'someone@else.test', [_neighbour('h')] * 9)
    top, beat, caught = select_top([wire, same, paper, tech, week, unknown], config)
    # 'same' and 'paper' are one story: told in the priority paper's words, carried by all three of its feed
    # articles (3 + 2), so it leads; the stranger, the tech and the week-ahead letters never compete.
    assert [item.headline for item in top] == ['Paper story', 'Wire story']
    assert [item.source_name for item in top] == ['Paper', 'Wire']
    assert (beat, caught) == (0, 0)
    assert [item.headline for item in select_tech([tech, wire], config)] == ['AI story']


def test_a_telling_the_feeds_did_not_carry_merges_by_its_own_likeness_and_brings_its_beat():
    """The first test issue printed one inflation story twice — the second telling had no feed article to
    share. Alike at the threshold, the tellings are one story; one telling on the beat puts the story on it, and
    the engine's citation of any telling's article is its reaction."""
    config = _config(top_stories=3)
    catch = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT - timedelta(hours=3))
    off_topic = _match('Chief to testify', 'wire@wire.test', [_neighbour('a', catches=[catch])], topic='markets')
    on_topic = _match('Chief to testify on chip smuggling', 'wire@wire.test', [], topic='central_banks_rates',
                      sent_at=_SENT + timedelta(hours=5))
    other = _match('Something else', 'wire@wire.test', [_neighbour('b')])
    embeddings = {'Chief to testify': [1.0, 0.0], 'Chief to testify on chip smuggling': [0.9, 0.1],
                  'Something else': [0.0, 1.0]}
    top, beat, caught = select_top([off_topic, on_topic, other], config, embeddings)
    assert [item.headline for item in top] == ['Chief to testify', 'Something else']
    assert (beat, caught) == (1, 1) and top[0].tag.startswith('Engine: cited')
    # Without the embeddings the two tellings stay apart: the reaction stays with the telling whose article was
    # cited (a reaction is shown on or off the beat), and the beat with the telling that has it.
    apart, beat_apart, _ = select_top([off_topic, on_topic, other], config)
    assert [item.tag.split(' Tue')[0] for item in apart] == ['Engine: cited', '', 'Engine: not flagged']
    assert beat_apart == 1


def test_the_stories_below_the_top_are_the_next_cut_of_the_same_ranking():
    config = _config(top_stories=1, more_stories=2)
    stories = [_match(f'Story {n}', 'wire@wire.test', [_neighbour(f'{n}-{k}') for k in range(n)])
               for n in (1, 4, 2, 3)]
    top, _beat, _caught = select_top(stories, config)
    more = select_more(stories, config)
    assert [item.headline for item in top] == ['Story 4']
    assert [item.headline for item in more] == ['Story 3', 'Story 2']           # 'Story 1' is past the cut
    assert more[0].link == 'https://www.feed_a.test/3-0' and more[0].source_name == 'Wire'
    assert select_more(stories, _config(top_stories=1, more_stories=0)) == []


def test_the_tech_section_has_its_own_ranking_and_its_own_small_print_cut():
    config = _config(tech_stories=2, tech_more_stories=2)
    letters = [_match(f'AI {n}', 'ai@ai.test', [_neighbour(f'ai{n}-{k}') for k in range(n)]) for n in (1, 4, 2, 3, 5)]
    assert [item.headline for item in select_tech(letters, config)] == ['AI 5', 'AI 4']
    assert [item.headline for item in select_tech_more(letters, config)] == ['AI 3', 'AI 2']
    assert select_tech_more(letters, _config(tech_stories=2)) == []                 # off by default


def test_a_story_shown_up_top_is_not_shown_again_among_the_tech_stories():
    """2 December: the same cryptography story stood in the top stories (from a top newsletter) and in tech & AI
    (from the tech letter). One grouping across both sections: shown once, up top; and a section that loses a story
    that way is shorter, never padded."""
    config = _config(top_stories=1, more_stories=1, tech_stories=2)
    paper = _match('Lattice attack reported', 'daily@paper.test', [_neighbour('a'), _neighbour('b')])
    wire = _match('Wire story', 'wire@wire.test', [_neighbour('c')])
    hidden = _match('Third story', 'wire@wire.test', [])                            # ranked past the cut
    ai_same = _match('Model finds lattice attack', 'ai@ai.test', [_neighbour('b')])
    ai_other = _match('Model released', 'ai@ai.test', [_neighbour('d')])
    ai_hidden = _match('Model also reads third story', 'ai@ai.test', [])
    embeddings = {'Third story': [1.0, 0.0], 'Model also reads third story': [0.95, 0.05],
                  'Lattice attack reported': [0.0, 1.0], 'Model finds lattice attack': [0.0, 1.0],
                  'Wire story': [0.0, -1.0], 'Model released': [-1.0, 0.0]}
    sections = select_sections([paper, wire, hidden, ai_same, ai_other, ai_hidden], config, embeddings)
    assert [i.headline for i in sections.top] == ['Lattice attack reported']
    assert [i.headline for i in sections.more] == ['Wire story']
    # The lattice story is up top, so tech drops it; the third story is not shown, so its tech telling may
    # stand in tech. Two tech stories asked for, two found — and none padded in.
    assert [i.headline for i in sections.tech] == ['Model released', 'Model also reads third story']
    fewer = select_sections([paper, ai_same], _config(top_stories=1, more_stories=0, tech_stories=2), embeddings)
    assert fewer.tech == [] and len(fewer.top) == 1


def test_a_story_a_recent_issue_showed_is_left_out_and_the_next_one_down_takes_its_place():
    """17 and 18 December carried the same scandal story twice, from two days' newsletters. A story alike to one
    shown in the last days (`shown_before`) is not ranked; a story that reads differently stays in."""
    config = _config(top_stories=1, more_stories=1, tech_stories=1)
    again = _match('Scandal: shares halve', 'daily@paper.test', [_neighbour(f'a{k}') for k in range(4)])
    fresh = _match('Bank holds rates', 'wire@wire.test', [_neighbour('b0'), _neighbour('b1')])
    third = _match('Port strike', 'wire@wire.test', [_neighbour('c0')])
    ai_again = _match('Scandal: the chip maker', 'ai@ai.test', [_neighbour('d0')])
    ai_fresh = _match('Model released', 'ai@ai.test', [])
    embeddings = {'Scandal: shares halve': [1.0, 0.0, 0.0], 'Scandal: the chip maker': [0.95, 0.05, 0.0],
                  'Bank holds rates': [0.0, 1.0, 0.0], 'Port strike': [0.0, 0.0, 1.0],
                  'Model released': [0.5, -0.5, 0.5]}
    shown_before = [[0.98, 0.02, 0.0]]                                              # yesterday's scandal story
    sections = select_sections([again, fresh, third, ai_again, ai_fresh], config, embeddings, shown_before)
    assert [i.headline for i in sections.top] == ['Bank holds rates']
    assert [i.headline for i in sections.more] == ['Port strike']
    assert [i.headline for i in sections.tech] == ['Model released']
    assert sections.repeats == 1                                                    # one group, two tellings
    unchanged = select_sections([again, fresh, third, ai_again, ai_fresh], config, embeddings)
    assert [i.headline for i in unchanged.top] == ['Scandal: shares halve'] and unchanged.repeats == 0
    assert sections.top[0].article_id == 'Bank holds rates'                         # kept for the next issue's memory


def test_a_story_lends_the_summaries_of_its_closest_feed_articles_as_context():
    near, far, third = _neighbour('near', 0.95), _neighbour('far', 0.80), _neighbour('third', 0.78)
    near.summary, far.summary, third.summary = 'The bank held.', 'The bank held.', 'Markets shrugged.'
    mail = _neighbour('mail', 0.99)
    mail.url, mail.summary = 'mail://inbox/m@x#0', 'The newsletter itself.'
    assert story_context(_match('h', 'x', [far, mail, near, third])) == ['The bank held.', 'Markets shrugged.']


def test_the_beat_count_takes_the_topic_or_the_senders_flag():
    config = _config(top_stories=3)
    catch = AppCatch(pipeline_id='stream_a', symbol='AAAUSD', at=_SENT - timedelta(hours=3))
    on_topic = _match('Rates', 'daily@paper.test', [_neighbour('a')], topic='central_banks_rates')
    coins = _match('Coin', 'coins@coins.test', [_neighbour('b', catches=[catch])])
    off_beat = _match('Culture', 'daily@paper.test', [_neighbour('c')], topic='other')
    top, beat, caught = select_top([on_topic, coins, off_beat], config)
    assert (len(top), beat, caught) == (3, 2, 1)
    tags = {item.headline: item.tag for item in top}
    assert tags['Rates'] == 'Engine: not flagged' and tags['Culture'] == ''
    assert tags['Coin'].startswith('Engine: cited')
    # The same reaction as a state, for the issue's colour, and the newsletter's arrival time beside it.
    assert {item.headline: item.state for item in top} == {'Rates': 'missed', 'Coin': 'cited', 'Culture': 'off'}
    assert all(item.sent_at == _SENT for item in top)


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
