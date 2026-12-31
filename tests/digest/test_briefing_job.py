"""One briefing run — the send-once rule, the word-budget refusal, the census, and the selection against a real
journal (the operator's briefing, step 2).

The run's logic is tested with its selection stubbed and a fake writer and sender; the selection itself once
against the migration-built test schema (`clean_db`), with neutral names throughout.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import psycopg
import pytest

from PIL import Image

from finiexragengine.core.digest.briefing_job import BriefingJob, format_census
from finiexragengine.core.digest.mascot import Mascot
from finiexragengine.core.digest.briefing_writer import BriefingWriteError
from finiexragengine.core.digest.mail_sender import SendResult
from finiexragengine.core.mail.mail_store import MailStore
from finiexragengine.core.mail.story_articles import story_url
from finiexragengine.core.observability.stage_timer import StageTimer
from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.types.article_types import Article
from finiexragengine.types.config_types.app_config_types import VectorStoreConfig
from finiexragengine.types.config_types.briefing_types import (
    BriefingConfig,
    BriefingPersonaConfig,
    BriefingSenderConfig,
)
from finiexragengine.types.digest_types import (
    BriefingAnswer,
    BriefingEpisode,
    BriefingItem,
    ImageCensus,
    ImageSubject,
    IndexedItem,
    IndexedLine,
    FollowUp,
    MarkedBriefingAnswer,
    MarkedItem,
    PersonaBriefingAnswer,
    StoryImage,
    StoryTile,
    BriefingSelection,
    CoBriefingAnswer,
    CoItem,
    CoWindow,
    EditorialLine,
    FieldReport,
    InlineImage,
    WrittenBriefing,
)

UTC = timezone.utc
_NOW = datetime(2026, 12, 1, 5, 0, 10, tzinfo=UTC)          # Tue 06:00:10 in Berlin
_DIMS = 1536


def _config(tmp_path: Path, **overrides: object) -> BriefingConfig:
    values = dict(briefing_id='test', timezone='Europe/Berlin', weekdays=['mon', 'tue', 'wed', 'thu', 'fri', 'sat'],
                  recipients=['reader@example.test'], output_dir=str(tmp_path), max_words=50,
                  refuse_over_words=60, mail_source='inbox')
    values.update(overrides)
    return BriefingConfig(**values)


def _selection(top: int = 1, episodes: int = 0) -> BriefingSelection:
    episode = BriefingEpisode(episode_id='e', pipeline_id='stream_a', symbol='AAAUSD', started_at=_NOW, sources=3)
    return BriefingSelection(since=_NOW - timedelta(days=1), until=_NOW, stories=7,
                             top=[BriefingItem(headline=f'Headline {i}', facts=f'Fact {i} one. Fact {i} two.',
                                               source_name='Paper') for i in range(top)],
                             episodes=[episode] * episodes, unconfirmed=[episode] * episodes)


class _Writer:
    """Answers with prose of the given lengths, one per call; an int is a word count, an exception is raised."""

    def __init__(self, *answers: object) -> None:
        self.answers, self.calls = list(answers), 0
        self.windows: List[Optional[CoWindow]] = []

    def write(self, selection: BriefingSelection, issue_date: str, co: Optional[CoWindow] = None) -> WrittenBriefing:
        answer = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        self.windows.append(co)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, BriefingAnswer):
            return WrittenBriefing(answer=answer, prompt_tokens=1, completion_tokens=1, usd=0.01)
        words = ' '.join(['word'] * (int(answer) - 2))
        written = BriefingAnswer(intro='', top=[IndexedItem(index=i, title='a b', text=words)
                                                for i in range(len(selection.top))],
                                 more=[IndexedLine(index=i, line='one line') for i in range(len(selection.more))],
                                 tech=[], tech_more=[], feeds=[], week_ahead=[], today=[], outcomes=[])
        return WrittenBriefing(answer=written, prompt_tokens=1, completion_tokens=1, usd=0.01)


class _Sender:
    def __init__(self, result: Optional[SendResult] = None) -> None:
        self.sent: List[Sequence[str]] = []
        self.result = result or SendResult(accepted=1)

    def send(self, recipients: Sequence[str], subject: str, text: str, html: Optional[str] = None,
             related: Sequence[InlineImage] = ()) -> SendResult:
        self.sent.append(list(recipients))
        self.related = list(related)
        return self.result


class _StubbedJob(BriefingJob):
    def __init__(self, config: BriefingConfig, writer: _Writer, sender: Optional[_Sender],
                 selection: BriefingSelection, images: Optional[object] = None,
                 mascot: Optional[Mascot] = None, co_mascot: Optional[Mascot] = None) -> None:
        super().__init__(config, database_url='unused', store=None, mail_store=None, feed_source_ids=[],
                         writer=writer, sender=sender, images=images, mascot=mascot, co_mascot=co_mascot)
        self._selection = selection

    def select(self, now: datetime, timer: Optional[StageTimer] = None) -> BriefingSelection:
        return self._selection


def test_a_preview_keeps_the_issue_and_sends_nothing(tmp_path):
    sender = _Sender()
    result = _StubbedJob(_config(tmp_path), _Writer(40), sender, _selection()).run(_NOW, send=False)
    assert result.error is None and result.sent == 0 and not sender.sent
    assert Path(result.preview).read_text(encoding='utf-8').startswith('<!doctype html>')
    assert result.slot == '2026-12-01' and result.words == 40 and result.usd == pytest.approx(0.01)
    assert format_census(result).endswith('preview only')


def test_an_issue_goes_out_once_per_day_unless_forced_and_a_test_send_records_nothing(tmp_path):
    config = _config(tmp_path)
    sender = _Sender()
    job = _StubbedJob(config, _Writer(40), sender, _selection())
    first = job.run(_NOW, send=True)
    assert first.sent == 1 and sender.sent == [['reader@example.test']]
    again = job.run(_NOW + timedelta(minutes=30), send=True)                 # a restart inside the slot
    assert again.skipped == 'issue 2026-12-01 already sent' and len(sender.sent) == 1
    assert format_census(again) == 'test 2026-12-01 · skipped: issue 2026-12-01 already sent'
    assert job.run(_NOW, send=True, force=True).sent == 1 and len(sender.sent) == 2
    # A test send to another address, the next day: sent, and the scheduled issue of that day still goes out.
    next_day = _NOW + timedelta(days=1)
    job.run(next_day, send=True, record=False, recipients=['tester@example.test'])
    assert sender.sent[-1] == ['tester@example.test']
    assert job.run(next_day, send=True).sent == 1 and sender.sent[-1] == ['reader@example.test']


def test_on_a_day_off_nothing_goes_out_unless_forced_and_a_preview_still_works(tmp_path):
    """Christmas Day (`skip_dates`): the scheduled run spends nothing and records nothing; the operator's preview
    and a forced send still work — a day off is the schedule's, not a lock."""
    christmas = datetime(2026, 12, 25, 5, 0, 10, tzinfo=UTC)
    writer, sender = _Writer(40), _Sender()
    job = _StubbedJob(_config(tmp_path, skip_dates=['2026-12-25']), writer, sender, _selection())
    off = job.run(christmas, send=True)
    assert off.skipped == 'a day off (skip_dates) — the next issue covers it'
    assert (writer.calls, sender.sent, off.usd) == (0, [], None)
    assert format_census(off) == 'test 2026-12-25 · skipped: a day off (skip_dates) — the next issue covers it'
    assert job.run(christmas, send=False).preview and writer.calls == 1 and not sender.sent
    assert job.run(christmas, send=True, force=True).sent == 1
    assert job.run(christmas + timedelta(days=1), send=True).sent == 1           # the 26th is no day off


def test_an_issue_over_the_limit_is_written_once_more_and_then_the_shorter_one_goes_out(tmp_path):
    writer = _Writer(80, 45)
    result = _StubbedJob(_config(tmp_path), writer, _Sender(), _selection()).run(_NOW, send=True)
    assert writer.calls == 2 and result.words == 45 and result.sent == 1 and result.usd == pytest.approx(0.02)
    assert result.notes == []

    sender = _Sender()
    long = _StubbedJob(_config(tmp_path / 'other'), _Writer(90, 80), sender, _selection()).run(_NOW, send=True)
    assert long.sent == 1 and long.words == 80 and long.error is None
    assert long.notes == ['sent over the word limit: 80 words (limit 60)']
    assert 'note: sent over the word limit' in format_census(long) and format_census(long).endswith('sent 1')


def test_a_short_answer_loses_one_item_not_the_issue(tmp_path):
    """Thursday 3 December: twice the answer had four top texts for five stories, and the issue was refused. Paired
    by index, the missing story is shown with its own headline and facts, and the rest keep their texts."""
    selection = _selection(top=3)
    answer = BriefingAnswer(intro='A day.', top=[IndexedItem(index=2, title='Third written', text='Third text.'),
                                                 IndexedItem(index=0, title='First written', text='First text.'),
                                                 IndexedItem(index=0, title='Again', text='ignored'),
                                                 IndexedItem(index=7, title='Out of range', text='ignored')],
                            more=[], tech=[], tech_more=[], feeds=[], week_ahead=[], today=[], outcomes=[])
    sender = _Sender()
    result = _StubbedJob(_config(tmp_path, refuse_over_words=500), _Writer(answer), sender, selection).run(
        _NOW, send=True)
    assert result.sent == 1 and result.fallbacks == 1
    issue = Path(result.preview).read_text(encoding='utf-8')
    assert issue.index('First written') < issue.index('Headline 1') < issue.index('Third written')
    assert 'Fact 1 one.' in issue and 'Fact 1 two.' not in issue                # the first sentence only
    assert '1 filled from their own headline' in format_census(result)


def test_a_failed_writing_call_still_sends_an_issue_and_a_failed_send_is_reported(tmp_path, caplog):
    sender = _Sender()
    with caplog.at_level(logging.WARNING):
        failed = _StubbedJob(_config(tmp_path), _Writer(BriefingWriteError('bad answer', 0.004)), sender,
                             _selection()).run(_NOW, send=True)
    assert failed.sent == 1 and failed.error is None and failed.fallbacks == 1
    assert failed.usd == pytest.approx(0.008)                                  # both refused answers were paid
    assert failed.notes == ['writing failed: BriefingWriteError: bad answer'] * 2
    issue = Path(failed.preview).read_text(encoding='utf-8')
    assert "the writing call did not answer" in issue and 'Headline 0' in issue
    assert '[BRIEFING] test 2026-12-01' in caplog.text

    bounced = _StubbedJob(_config(tmp_path / 'b'), _Writer(40), _Sender(SendResult(error='SMTPAuthenticationError 535')),
                          _selection()).run(_NOW, send=True)
    assert bounced.error == 'SMTPAuthenticationError 535'
    # Not recorded: the next run of the day tries again.
    assert not (tmp_path / 'b' / 'test' / 'state.json').exists()
    # Reached some of a list before the session failed: recorded, so a rerun never sends twice to those it reached.
    partly = _StubbedJob(_config(tmp_path / 'p'), _Writer(40), _Sender(SendResult(accepted=2, unsent=1,
                                                                                  error='SMTPDataError 550')),
                         _selection()).run(_NOW, send=True)
    assert (tmp_path / 'p' / 'test' / 'state.json').exists()
    assert format_census(partly).endswith('sent 2, 1 not reached: SMTPDataError 550')


def test_without_a_newsletter_story_the_issue_says_so_and_spends_nothing(tmp_path):
    writer = _Writer(40)
    alarms = _StubbedJob(_config(tmp_path), writer, _Sender(), _selection(top=0, episodes=1)).run(_NOW, send=True)
    assert alarms.sent == 1 and writer.calls == 0 and alarms.notes == ['no newsletter story in the window']
    assert 'the mail intake may be stuck' in Path(alarms.preview).read_text(encoding='utf-8')
    nothing = _StubbedJob(_config(tmp_path / 'n'), writer, _Sender(), _selection(top=0)).run(_NOW, send=True)
    assert nothing.skipped == 'nothing in the window' and writer.calls == 0
    unsent = _StubbedJob(_config(tmp_path / 'u'), _Writer(40), None, _selection()).run(_NOW, send=True)
    assert unsent.error == 'outbound mail is not configured on this machine'


# ── the selection against a real journal ─────────────────────────────────────

def _vec(*leading: float) -> List[float]:
    return list(leading) + [0.0] * (_DIMS - len(leading))


def _article(article_id: str, url: str, published_at: datetime, source_id: str, title: str = '',
             summary: str = 'facts') -> Article:
    return Article(article_id=article_id, source_id=source_id, source_weight=1.0, url=url,
                   title=title or f'title {article_id}', summary=summary, language='en',
                   published_at=published_at, fetched_at=published_at)


def _mail(conn: psycopg.Connection, mail_id: str, message_id: str, sender: str, sent_at: datetime,
          stories: List[dict]) -> None:
    conn.execute("INSERT INTO mail_raw (mail_id, source_id, message_id, folder, sender, subject, sent_at, verdict, "
                 "text) VALUES (%s, 'inbox', %s, 'INBOX', %s, 'subject', %s, 'accepted', 'text')",
                 (mail_id, message_id, sender, sent_at))
    conn.execute("INSERT INTO mail_extracts (mail_id, extract_version, model, prompt_hash, stories) "
                 "VALUES (%s, 1, 'm', 'h', %s)", (mail_id, json.dumps(stories)))


def test_the_selection_reads_stories_episodes_and_the_week_ahead_from_the_journal(clean_db, tmp_path):
    store = PgVectorStore(VectorStoreConfig(), clean_db, dimensions=_DIMS, embedding_model='test-embed')
    story_at = _NOW - timedelta(hours=3)
    week_at = _NOW - timedelta(days=2)                         # Sunday: before the window, inside the week
    episode_id = 'stream_a:Q:2026-11-30T20:00:00Z'
    store.upsert([
        _article('story', story_url('inbox', '<m1@paper.test>', 0), story_at, 'inbox', 'Rates held',
                 'The bank held rates.'),
        _article('feed', 'https://www.feed.test/rates', story_at - timedelta(hours=9), 'feed_a'),
        _article('wk0', story_url('inbox', '<w1@wire.test>', 0), week_at, 'inbox', 'Rate decision Wednesday'),
        _article('wk1', story_url('inbox', '<w1@wire.test>', 1), week_at, 'inbox', 'Jobs report Friday'),
        # The same Sunday, a newsletter previews the rate decision — inside a window that holds the week-ahead
        # issue too, a preview that must not be read as an outcome.
        _article('preview', story_url('inbox', '<p1@paper.test>', 0), week_at + timedelta(hours=2), 'inbox',
                 'Rate decision ahead'),
        # An article no newsletter story matches, which sets off an alarm of its own.
        _article('alarm', 'https://www.feed.test/alarm', _NOW - timedelta(hours=5), 'feed_a', 'Coin jumps',
                 'The coin jumped 9% in an hour.'),
    ], [_vec(1.0), _vec(0.97, 0.03), _vec(0.9, 0.1), _vec(0.0, 0.0, 1.0), _vec(0.9, 0.1), _vec(0.0, 0.0, 0.0, 1.0)])
    with psycopg.connect(clean_db) as conn:
        _mail(conn, 'k1', '<m1@paper.test>', 'daily@paper.test', story_at,
              [{'headline': 'Rates held', 'facts': 'The bank held rates.', 'topic': 'central_banks_rates'}])
        _mail(conn, 'k2', '<w1@wire.test>', 'week@wire.test', week_at, [])
        envelope = {'timestamp': '2026-11-30T20:10:00Z', 'result': [
            {'symbol': 'AAAUSD', 'signal': 'SELL', 'sentiment_score': -0.6, 'urgency': 0.9, 'is_breaking': True,
             'breaking_episode_id': episode_id, 'breaking_episode_start': '2026-11-30T20:00:00Z',
             'sources': [{'article_id': 'feed', 'title': 'Rates held, wire says', 'url': 'https://www.feed.test/rates'}]}]}
        conn.execute("INSERT INTO outcomes (pipeline_id, ts, status, envelope) VALUES ('stream_a', %s, 'success', %s)",
                     (datetime(2026, 11, 30, 20, 10, tzinfo=UTC), json.dumps(envelope)))
        lone = {'timestamp': '2026-12-01T00:20:00Z', 'result': [
            {'symbol': 'BBBUSD', 'signal': 'BUY', 'sentiment_score': 0.7, 'urgency': 0.8, 'is_breaking': True,
             'breaking_episode_id': 'stream_a:Q:2026-12-01T00:10:00Z', 'breaking_episode_start': '2026-12-01T00:10:00Z',
             'sources': [{'article_id': 'alarm', 'title': 'Coin jumps', 'url': 'https://www.feed.test/alarm'}]}]}
        conn.execute("INSERT INTO outcomes (pipeline_id, ts, status, envelope) VALUES ('stream_a', %s, 'success', %s)",
                     (datetime(2026, 12, 1, 0, 20, tzinfo=UTC), json.dumps(lone)))
        conn.commit()

    config = _config(tmp_path, pipelines=['stream_a'], engine_topics=['central_banks_rates'], match_threshold=0.8,
                     senders=[BriefingSenderConfig(sender='daily@paper.test', name='Paper', priority=2),
                              BriefingSenderConfig(sender='week@wire.test', name='Week', section='week_ahead')])
    job = BriefingJob(config, database_url=clean_db, store=store, mail_store=MailStore(clean_db),
                      feed_source_ids=['feed_a'], writer=_Writer(40), sender=None)
    selection = job.select(_NOW)

    assert selection.since == datetime(2026, 11, 30, 5, 0, tzinfo=UTC)       # Monday's slot
    assert [item.headline for item in selection.top] == ['Rates held']
    top = selection.top[0]
    assert top.link == 'https://www.feed.test/rates' and top.link_site == 'feed.test'
    # Dated by the row that cited the article (21:10), not the episode's opening (21:00, under an hour before).
    assert top.tag.startswith('Engine: flagged Mon 21:10 · stream_a AAAUSD · 6 h before')
    assert (selection.beat_top, selection.beat_caught) == (1, 1)
    assert [(e.episode_id, e.confirmed, e.signal) for e in selection.episodes] == [
        (episode_id, True, 'SELL'), ('stream_a:Q:2026-12-01T00:10:00Z', False, 'BUY')]
    # The alarm no newsletter carried, told by the article that set it off — its summary read from the corpus.
    (alone,) = selection.unconfirmed
    assert (alone.trigger_article_id, alone.trigger_title, alone.trigger_summary) == (
        'alarm', 'Coin jumps', 'The coin jumped 9% in an hour.')
    # The week-ahead issue in its own order; the rate item followed by the window's story, the jobs item not.
    assert [item.headline for item in selection.week_ahead] == ['Rate decision Wednesday', 'Jobs report Friday']
    # Followed by the window's story, labelled with its newsletter and day; the jobs item not followed.
    assert selection.week_ahead[0].follow_ups == [FollowUp(text='Rates held: The bank held rates.',
                                                           source='Paper · Tue 1/12')]
    assert selection.week_ahead[1].follow_ups == []
    assert (selection.week_ahead_fresh, selection.week_ahead_source, selection.week_ahead_sent) == (
        False, 'Week', week_at)                                               # it arrived before the window

    # Monday's issue: the window (Saturday's slot → Monday) holds the week-ahead issue itself — fresh, so its
    # preview is printed and no follow-up is looked for, though Sunday's preview story is as alike as can be.
    monday = job.select(datetime(2026, 11, 30, 5, 0, 10, tzinfo=UTC))
    assert monday.week_ahead_fresh is True and len(monday.week_ahead) == 2
    assert all(item.follow_ups == [] for item in monday.week_ahead)


def _published_issue(directory: Path, day: str, slot: str, **sections: List[dict]) -> None:
    """A kept selection as a run leaves it, with only the sections the memory reads."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f'issue_{day}_{slot}.json').write_text(json.dumps(sections), encoding='utf-8')


def test_a_story_the_last_issues_showed_is_left_out_and_a_week_ahead_item_finds_a_looser_follow_up(clean_db, tmp_path):
    """The memory across issues (17/18 December: one scandal story on two days) and the follow-up's own, looser
    threshold (15–18 December: no follow-up all week at the merge threshold of 0.6)."""
    store = PgVectorStore(VectorStoreConfig(), clean_db, dimensions=_DIMS, embedding_model='test-embed')
    yesterday = _NOW - timedelta(hours=26)                   # Mon 04:00 CET: inside Monday's issue window
    today = _NOW - timedelta(hours=3)
    week_at = _NOW - timedelta(days=2)
    store.upsert([
        _article('shown', story_url('inbox', '<y1@paper.test>', 0), yesterday, 'inbox', 'Scandal: shares halve'),
        _article('old-file', story_url('inbox', '<y1@paper.test>', 1), yesterday, 'inbox', 'Port strike begins'),
        _article('again', story_url('inbox', '<t1@paper.test>', 0), today, 'inbox', 'Scandal: chief admits more'),
        _article('fresh', story_url('inbox', '<t1@paper.test>', 1), today, 'inbox', 'Bank holds rates',
                 'The bank held its rate at 2%.'),
        _article('test-send', story_url('inbox', '<t1@paper.test>', 2), today, 'inbox', 'Harbour reopens'),
        _article('wk0', story_url('inbox', '<w1@wire.test>', 0), week_at, 'inbox', 'Rate decision Thursday'),
    ], [_vec(1.0), _vec(0.0, 0.0, 1.0), _vec(0.97, 0.03), _vec(0.0, 1.0), _vec(0.0, 0.0, 0.0, 1.0),
        _vec(0.0, 0.55, 0.0, 0.0, 0.835)])                   # 0.55 alike to 'Bank holds rates'
    with psycopg.connect(clean_db) as conn:
        _mail(conn, 'y1', '<y1@paper.test>', 'daily@paper.test', yesterday, [])
        _mail(conn, 't1', '<t1@paper.test>', 'daily@paper.test', today, [])
        _mail(conn, 'w1', '<w1@wire.test>', 'week@wire.test', week_at, [])
        conn.commit()
    config = _config(tmp_path, weekdays=['mon', 'tue', 'wed', 'thu', 'fri'], match_threshold=0.8, top_stories=3,
                     senders=[BriefingSenderConfig(sender='daily@paper.test', name='Paper', priority=2),
                              BriefingSenderConfig(sender='week@wire.test', name='Week', section='week_ahead')])
    directory = tmp_path / 'test'
    # Monday's issue showed the scandal by id; Friday's, kept before selections carried ids, the strike by headline;
    # a test send on Monday afternoon showed the harbour story to its tester only — not a reader's issue.
    _published_issue(directory, '2026-11-30', '0600', top=[{'article_id': 'shown', 'headline': 'Scandal: shares halve'}])
    _published_issue(directory, '2026-11-27', '0600', more=[{'headline': 'Port strike begins'}])
    _published_issue(directory, '2026-11-30', '1412', top=[{'article_id': 'test-send', 'headline': 'Harbour reopens'}])
    job = BriefingJob(config, database_url=clean_db, store=store, mail_store=MailStore(clean_db),
                      feed_source_ids=['feed_a'], writer=_Writer(40), sender=None)

    since = datetime(2026, 11, 30, 5, 0, tzinfo=UTC)
    assert job._shown_before(since) == [_vec(1.0)]                       # Friday is past three days back from Monday
    selection = job.select(_NOW)
    assert [item.headline for item in selection.top] == ['Bank holds rates', 'Harbour reopens']
    assert selection.repeats == 1 and selection.top[0].article_id == 'fresh'
    assert selection.week_ahead[0].follow_ups == [FollowUp(text='Bank holds rates: The bank held its rate at 2%.',
                                                           source='Paper · Tue 1/12')]
    assert job._shown_before(since + timedelta(days=-1)) == []          # Sunday: no issue kept that day or before
    # Four days back reaches Friday's file, matched by its headline.
    assert len(BriefingJob(config.model_copy(update={'repeat_days': 4}), database_url=clean_db, store=store,
                           mail_store=MailStore(clean_db), feed_source_ids=[], writer=_Writer(40),
                           sender=None)._shown_before(since)) == 2
    stricter = BriefingJob(config.model_copy(update={'follow_up_threshold': 0.6}), database_url=clean_db, store=store,
                           mail_store=MailStore(clean_db), feed_source_ids=['feed_a'], writer=_Writer(40), sender=None)
    assert stricter.select(_NOW).week_ahead[0].follow_ups == []
    assert BriefingJob(config.model_copy(update={'repeat_days': 0}), database_url=clean_db, store=store,
                       mail_store=MailStore(clean_db), feed_source_ids=[], writer=_Writer(40),
                       sender=None)._shown_before(since) == []


# ── the persona ──────────────────────────────────────────────────────────────

def _mascot(directory: Path) -> Mascot:
    """A two-picture set: a calm morning emote and the sign-off."""
    (directory / 'emotes').mkdir(parents=True)
    for name in ('coffee', 'wink'):
        Image.new('RGBA', (60, 50), (0, 0, 255, 255)).save(directory / 'emotes' / f'{name}.png')
    index = {'persona': {'name': 'Pip'}, 'vocabulary': {'tone': {'neutral': ['calm']}}, 'assets': [
        {'id': 'emotes.coffee', 'file': 'emotes/coffee.png', 'category': 'emote', 'emotion': 'calm', 'moment': 'morning'},
        {'id': 'emotes.wink', 'file': 'emotes/wink.png', 'category': 'emote', 'emotion': 'playful',
         'moment': 'sign-off'}]}
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    return Mascot(directory)


def _persona_answer(outro: str) -> PersonaBriefingAnswer:
    return PersonaBriefingAnswer(intro='Good morning. The bank held.', top=[IndexedItem(index=0, title='Rates held',
                                                                                         text='The bank held rates.')],
                                 more=[], tech=[], tech_more=[], feeds=[], week_ahead=[], today=[], outcomes=[],
                                 mood='calm', outro=outro)


def test_written_as_the_persona_the_issue_opens_with_its_byline_and_signs_the_outro(tmp_path):
    config = _config(tmp_path / 'out', max_words=200, refuse_over_words=300, prompt_version=10,
                     persona=BriefingPersonaConfig(enabled=True, name='Pip', role='Market robot', picture_px=64,
                                                   sign_off_px=32))
    mascot, sender = _mascot(tmp_path / 'set'), _Sender()
    result = _StubbedJob(config, _Writer(_persona_answer('And finally: a horse beat the robot.')), sender,
                         _selection(), mascot=mascot).run(_NOW, send=True)
    # Each portrait at its configured diameter: the byline's emotion, the signature's sign-off.
    assert [image.cid for image in sender.related] == ['mascot-emotes-coffee-64@briefing',
                                                       'mascot-emotes-wink-32@briefing']
    assert (result.mood, result.mood_picture, result.outro_words) == ('calm', 'emotes.coffee', 7)
    assert 'mood calm (emotes.coffee), outro 7 words' in format_census(result)
    kept = Path(result.preview).read_text(encoding='utf-8')
    assert 'And finally: a horse beat the robot.' in kept and 'alt="Pip, calm"' in kept
    assert kept.count('>Pip</p>') == 2 and kept.count('>Market robot</p>') == 2      # the byline and the signature
    assert 'cid:' not in kept                                                # the kept page opens on its own

    # No story invited an outro: the intro's picture only, and the census says so.
    quiet = _StubbedJob(config.model_copy(update={'output_dir': str(tmp_path / 'q')}), _Writer(_persona_answer('')),
                        _Sender(), _selection(), mascot=mascot).run(_NOW, send=False)
    assert quiet.outro_words == 0 and 'mood calm (emotes.coffee), no outro' in format_census(quiet)
    assert Path(quiet.preview).read_text(encoding='utf-8').count('>Pip</p>') == 1     # the byline, no signature
    # The call failed: no emotion was named, so the mascot stays out of the issue that still goes out.
    failed = _StubbedJob(config.model_copy(update={'output_dir': str(tmp_path / 'f')}),
                         _Writer(BriefingWriteError('refused', None)), _Sender(), _selection(), mascot=mascot)
    outcome = failed.run(_NOW, send=True)
    assert outcome.sent == 1 and outcome.mood == '' and 'mood' not in format_census(outcome)
    assert '>Pip</p>' not in Path(outcome.preview).read_text(encoding='utf-8')      # nor its byline



# ── the second correspondent ─────────────────────────────────────────────────

def _cast(directory: Path) -> Tuple[Mascot, Mascot]:
    """The persona with a desk picture, a sign-off and one cheerful scene; the second correspondent with a picture of
    one place, a plain one and her sign-off."""
    (directory / 'emotes').mkdir(parents=True)
    pictures = [('pip', 'coffee', 'calm', 'morning', {}), ('pip', 'wink', 'playful', 'sign-off', {}),
                ('pip', 'rack', 'confident', 'scene-a', {}),
                ('ana', 'city', 'pensive', 'on-location', {'place': 'Capital City'}),
                ('ana', 'notes', 'calm', 'on-location', {}), ('ana', 'wink', 'playful', 'sign-off', {})]
    assets = []
    for who, name, emotion, moment, extra in pictures:
        Image.new('RGBA', (60, 50), (0, 0, 255, 255)).save(directory / 'emotes' / f'{who}-{name}.png')
        assets.append({'id': f'emotes.{who}.{name}', 'file': f'emotes/{who}-{name}.png', 'category': 'emote',
                       'character': who, 'emotion': emotion, 'moment': moment, **extra})
    index = {'persona': {'id': 'pip', 'name': 'Pip'}, 'assets': assets,
             'characters': {'pip': {'name': 'Pip'}, 'ana': {'name': 'Ana', 'palette': ['#000000', '#ff00aa']}},
             'vocabulary': {'tone': {'positive': ['joy', 'playful', 'confident'], 'neutral': ['calm', 'pensive'],
                                     'concerned': ['serious']}}}
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    return Mascot(directory), Mascot(directory, 'ana')


def _co_config(tmp_path: Path, **co: object) -> BriefingConfig:
    persona = BriefingPersonaConfig(enabled=True, name='Pip', role='Market robot', scenes={'scene-a': 'about racks'},
                                    scenes_per_week=1,
                                    co={'enabled': True, 'character': 'ana', 'role': 'Field robot',
                                        'field_reports_per_week': 3, **co})
    return _config(tmp_path / 'out', max_words=300, refuse_over_words=400, prompt_version=11, persona=persona)


def _co_answer(report: Optional[FieldReport] = None, scene: str = '', mood: str = 'calm') -> CoBriefingAnswer:
    """Two top stories, the second left out (filled from its own headline), and an editorial of two."""
    return CoBriefingAnswer(intro='Good morning. The bank held.',
                            top=[CoItem(index=0, title='Rates held', text='The bank held rates.', by='lead')],
                            more=[], tech=[], tech_more=[], feeds=[], week_ahead=[], today=[], outcomes=[], mood=mood,
                            field_report=report, scene=scene,
                            editorial=[EditorialLine(speaker='lead', text='Rates held, again.'),
                                       EditorialLine(speaker='co', text='Patience is policy.')])


_REPORT = FieldReport(section='top', index=0, place='  capital   city ', mood='pensive', text='My view: it waits.')


def _kept(directory: Path, name: str, report: bool, scene: bool = False, forced: bool = False) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    co = {'report': {'section': 'top', 'index': 0, 'place': 'X', 'picture': 'p'} if report else None,
          'scene': 'scene-a' if scene else None, 'forced': forced}
    (directory / name).write_text(json.dumps({'co': co}), encoding='utf-8')


def test_the_week_counts_scheduled_reports_and_scenes_only_and_a_forced_report_never_counts(tmp_path):
    config = _co_config(tmp_path)
    lead, ana = _cast(tmp_path / 'set')
    kept = tmp_path / 'out' / 'test'
    _kept(kept, 'issue_2026-11-29_0600.json', report=True, scene=True)     # last week's Sunday: another week
    _kept(kept, 'issue_2026-11-30_0600.json', report=True, scene=True)     # Monday's issue
    _kept(kept, 'issue_2026-11-30_1503.json', report=True)                 # a test send at another hour
    writer = _Writer(_co_answer(_REPORT))

    def run(day: int, **options: object) -> object:
        return _StubbedJob(config, writer, None, _selection(top=2), mascot=lead, co_mascot=ana).run(
            _NOW + timedelta(days=day), send=False, **options)

    tuesday = run(0)                                    # Monday counted once: open; the week's scene is used
    assert (writer.windows[-1].report, writer.windows[-1].scenes) == (True, {})
    assert (tuesday.co.reports_week, tuesday.co.reports_cap) == (2, 3)
    assert 'co: report capital city (emotes.ana.city) 2/3 this week' in format_census(tuesday)
    wednesday = run(1, co_report=True)                  # forced open; recorded as forced
    assert writer.windows[-1].report and 'this week, forced' in format_census(wednesday)
    assert json.loads(Path(wednesday.preview).with_suffix('.json').read_text(encoding='utf-8'))['co']['forced']
    run(2)                                              # Monday and Tuesday count, Wednesday's forced one does not
    assert writer.windows[-1].report
    friday = run(3)                                     # Monday, Tuesday, Thursday: the week's three are used
    assert (writer.windows[-1].report, writer.windows[-1].scenes) == (False, {})
    assert friday.co.report_place == '' and friday.co.dropped == ['report (closed)']
    line = format_census(friday)
    assert 'co: no report (3/3 this week)' in line and 'report (closed) dropped' in line
    record = json.loads(Path(friday.preview).with_suffix('.json').read_text(encoding='utf-8'))
    assert record['co'] == {'report': None, 'scene': None, 'forced': False}
    assert 'patched in' not in Path(friday.preview).read_text(encoding='utf-8')
    # A new week opens both again.
    run(6)
    assert (writer.windows[-1].report, writer.windows[-1].scenes) == (True, {'scene-a': 'about racks'})


def _kept_with_lines(directory: Path, name: str, report: Optional[str], editorial: List[str]) -> None:
    """A kept scheduled record as `_keep` writes it with a second correspondent: what was shown and the lines."""
    directory.mkdir(parents=True, exist_ok=True)
    co = {'report': {'section': 'top', 'index': 0, 'place': 'X', 'picture': 'p'} if report else None,
          'scene': None, 'forced': False}
    written = {'report': report, 'editorial': [{'speaker': 'co' if i % 2 else 'lead', 'text': text}
                                               for i, text in enumerate(editorial)]}
    (directory / name).write_text(json.dumps({'co': co, 'written': written}), encoding='utf-8')


def test_reports_kept_apart_close_after_a_report_day_and_the_last_issues_lines_reach_the_writer(tmp_path):
    config = _co_config(tmp_path, field_reports_apart=True)
    lead, ana = _cast(tmp_path / 'set')
    kept = tmp_path / 'out' / 'test'
    _kept_with_lines(kept, 'issue_2026-11-30_0600.json', 'From the capital: it waits.',
                     ['The week opens slowly.', 'In the capital, I would keep it apart.'])
    _kept_with_lines(kept, 'issue_2026-11-30_1503.json', 'A test send, never read.', ['Never read either.'])
    (kept / 'issue_2026-11-27_0600.json').write_text(json.dumps({'co': {'report': None}}), encoding='utf-8')
    writer = _Writer(_co_answer(_REPORT))

    def run(day: int, **options: object) -> object:
        return _StubbedJob(config, writer, None, _selection(top=2), mascot=lead, co_mascot=ana).run(
            _NOW + timedelta(days=day), send=False, **options)

    # Tuesday: Monday had a report — closed although the week's count allows it, and the census says why.
    tuesday = run(0)
    window = writer.windows[-1]
    assert window.report is False and tuesday.co.apart
    assert 'co: no report (1/3 this week, the last issue had one)' in format_census(tuesday)
    # Monday's lines reach the writer, newest first; a test send at another hour and an old record lend nothing.
    assert window.recent == [
        {'kind': 'report', 'speaker': 'co', 'text': 'From the capital: it waits.'},
        {'kind': 'editorial', 'speaker': 'lead', 'text': 'The week opens slowly.'},
        {'kind': 'editorial', 'speaker': 'co', 'text': 'In the capital, I would keep it apart.'}]
    record = json.loads(Path(tuesday.preview).with_suffix('.json').read_text(encoding='utf-8'))
    assert record['written'] == {'report': None, 'editorial': [{'speaker': 'lead', 'text': 'Rates held, again.'},
                                                               {'speaker': 'co', 'text': 'Patience is policy.'}]}
    # Wednesday: Tuesday had none — open again; Tuesday's own lines now come first.
    wednesday = run(1)
    assert writer.windows[-1].report and not wednesday.co.apart
    assert writer.windows[-1].recent[0] == {'kind': 'editorial', 'speaker': 'lead', 'text': 'Rates held, again.'}
    # Thursday: Wednesday had one — closed; a forced report opens it whatever, and says nothing of the rule.
    thursday = run(2, co_report=True)
    assert writer.windows[-1].report and not thursday.co.apart


def test_reports_are_not_kept_apart_by_default_and_a_new_week_never_looks_back(tmp_path):
    config = _co_config(tmp_path)
    lead, ana = _cast(tmp_path / 'set')
    kept = tmp_path / 'out' / 'test'
    _kept_with_lines(kept, 'issue_2026-11-30_0600.json', 'From the capital: it waits.', [])
    writer = _Writer(_co_answer(_REPORT))
    _StubbedJob(config, writer, None, _selection(top=2), mascot=lead, co_mascot=ana).run(_NOW, send=False)
    assert writer.windows[-1].report                  # off by default: Monday's report closes nothing
    apart = _co_config(tmp_path, field_reports_apart=True)
    _kept_with_lines(kept, 'issue_2026-12-06_0600.json', 'A Sunday report.', [])
    _StubbedJob(apart, writer, None, _selection(top=2), mascot=lead, co_mascot=ana).run(
        _NOW + timedelta(days=6), send=False)         # Monday 7.12: last week's issues never close this week's first
    assert writer.windows[-1].report


def test_the_code_settles_the_report_the_scene_and_the_marks_and_keeps_what_was_shown(tmp_path):
    config = _co_config(tmp_path)
    lead, ana = _cast(tmp_path / 'set')
    sender = _Sender()
    result = _StubbedJob(config, _Writer(_co_answer(_REPORT, scene='scene-a')), sender, _selection(top=2),
                         mascot=lead, co_mascot=ana).run(_NOW, send=True)
    # The report's story is hers whatever the answer said; a story the answer left out is the persona's. The calm
    # day has no calm scene picture: the scene is dropped and the persona stays at its desk.
    line = format_census(result)
    assert ('co: report capital city (emotes.ana.city) 1/3 this week · editorial 2 lines, 6 words · scene — · '
            'marks Ana 1, Pip 1 · scene scene-a (no fitting picture for calm) dropped') in line
    assert [image.cid for image in sender.related] == [
        'mascot-emotes-pip-coffee-76@briefing', 'mascot-emotes-pip-wink-40@briefing',
        'mascot-emotes-ana-city-76@briefing', 'mascot-emotes-ana-wink-40@briefing']
    page = Path(result.preview).read_text(encoding='utf-8')
    assert '… and now over to Ana, who has just patched in from capital city.' in page
    assert 'Ana · patched in from capital city' in page and 'background:#ff00aa' in page
    assert '<span style="font-weight:600">Ana</span> · Paper' in page and 'cid:' not in page
    record = json.loads(Path(result.preview).with_suffix('.json').read_text(encoding='utf-8'))
    assert record['co'] == {'report': {'section': 'top', 'index': 0, 'place': 'capital city',
                                       'picture': 'emotes.ana.city'}, 'scene': None, 'forced': False}
    # A cheerful day shows the scene instead of the desk, and the kept record names it.
    joyful = _StubbedJob(config.model_copy(update={'output_dir': str(tmp_path / 'j')}),
                         _Writer(_co_answer(scene='scene-a', mood='joy')), _Sender(), _selection(),
                         mascot=lead, co_mascot=ana).run(_NOW, send=False)
    assert 'scene scene-a (emotes.pip.rack)' in format_census(joyful) and joyful.co.report_place == ''
    assert json.loads(Path(joyful.preview).with_suffix('.json').read_text(encoding='utf-8'))['co']['scene'] == 'scene-a'
    # A report on a story the issue does not hold is dropped; with the marks off no source line carries a name.
    off = _co_config(tmp_path, story_marks=False).model_copy(update={'output_dir': str(tmp_path / 'o')})
    missing = _StubbedJob(off, _Writer(_co_answer(FieldReport(section='tech', index=0, place='Elsewhere',
                                                              mood='calm', text='My view.'))), _Sender(),
                          _selection(), mascot=lead, co_mascot=ana).run(_NOW, send=False)
    assert missing.co.dropped == ['report (no tech story 0)'] and missing.co.marks == {}
    assert '<span style="font-weight:600">' not in Path(missing.preview).read_text(encoding='utf-8')


def test_a_failed_call_shows_nothing_of_the_second_correspondent(tmp_path):
    lead, ana = _cast(tmp_path / 'set')
    result = _StubbedJob(_co_config(tmp_path), _Writer(BriefingWriteError('refused', None)), _Sender(), _selection(),
                         mascot=lead, co_mascot=ana).run(_NOW, send=True)
    assert result.sent == 1 and 'co: no report (0/3 this week) · no editorial · scene —' in format_census(result)
    page = Path(result.preview).read_text(encoding='utf-8')
    assert '>Ana' not in page and 'patched in' not in page and '<span style="font-weight:600">' not in page

class _Images:
    """A resolver that knows one subject."""

    def __init__(self, tile: Path) -> None:
        self.tile, self.asked = tile, []
        self.census = ImageCensus()

    def resolve(self, stories):
        self.asked = [list(subjects) for subjects in stories]
        self.census = ImageCensus(lookups=sum(len(s) for s in stories), cache_hits=1, fetched=0)
        image = StoryImage(kind='company', subject='Example Bank', item='Q1', commons='Example logo.svg',
                           licence='Public domain', artist='', tile=self.tile, raw=self.tile)
        return [StoryTile(path=self.tile, width=96, height=52, alt='Example Bank', images=(image,))
                if any(subject.name == 'Example Bank' for subject in subjects) else None for subjects in stories]


def test_with_markup_the_chosen_text_gets_its_images_and_the_issue_carries_them_out(tmp_path):
    tile = tmp_path / 'tile_Q1_abcd1234.png'
    tile.write_bytes(b'png-bytes')
    answer = MarkedBriefingAnswer(
        intro='', more=[], tech=[], tech_more=[], feeds=[], week_ahead=[], today=[], outcomes=[],
        top=[MarkedItem(index=0, title='Rates held', text='The bank held rates.', bold='The bank held rates',
                        images=[ImageSubject(kind='person', name='Jane Speaker'),       # quoted, not in the title
                                ImageSubject(kind='company', name='Example Bank')]),
             MarkedItem(index=1, title='Other', text='Something else.', bold='', images=[])])
    images, sender = _Images(tile), _Sender()
    config = _config(tmp_path / 'm', markup=True, prompt_version=6, image_sections=['top'])
    result = _StubbedJob(config, _Writer(answer), sender, _selection(top=2), images).run(_NOW, send=True)
    # Top only, in order; the person the title does not name is never asked for.
    assert images.asked == [[ImageSubject(kind='company', name='Example Bank')], []]
    assert (result.marked, result.bold, result.images, result.image_slots) == (2, 1, 1, 2)
    assert 'bold 1/2 · images 1/2 (cache 1/1, fetched 0)' in format_census(result)
    assert [image.cid for image in sender.related] == ['tile_Q1_abcd1234@briefing']
    # The kept page opens on its own: the tile as a data URI; the selection record names the image.
    kept = Path(result.preview).read_text(encoding='utf-8')
    assert 'src="data:image/png;base64,cG5nLWJ5dGVz"' in kept and 'cid:' not in kept
    record = json.loads(Path(result.preview).with_suffix('.json').read_text(encoding='utf-8'))
    assert record['images'] == {'top 0': [{'kind': 'company', 'subject': 'Example Bank', 'item': 'Q1',
                                           'commons': 'Example logo.svg', 'licence': 'Public domain'}]}

    # Without markup no image is asked for, and the census says nothing of either.
    plain = _StubbedJob(_config(tmp_path / 'p'), _Writer(40), _Sender(), _selection(), _Images(tile)).run(_NOW, send=True)
    assert plain.image_census is None and 'bold' not in format_census(plain)
