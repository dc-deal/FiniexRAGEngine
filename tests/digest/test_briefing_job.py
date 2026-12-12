"""One briefing run — the send-once rule, the word-budget refusal, the census, and the selection against a real
journal (the operator's briefing, step 2).

The run's logic is tested with its selection stubbed and a fake writer and sender; the selection itself once
against the migration-built test schema (`clean_db`), with neutral names throughout.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Sequence

import psycopg
import pytest

from finiexragengine.core.digest.briefing_job import BriefingJob, format_census
from finiexragengine.core.digest.briefing_writer import BriefingWriteError
from finiexragengine.core.digest.mail_sender import SendResult
from finiexragengine.core.mail.mail_store import MailStore
from finiexragengine.core.mail.story_articles import story_url
from finiexragengine.core.observability.stage_timer import StageTimer
from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.types.article_types import Article
from finiexragengine.types.config_types.app_config_types import VectorStoreConfig
from finiexragengine.types.config_types.briefing_types import BriefingConfig, BriefingSenderConfig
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
    StoryImage,
    StoryTile,
    BriefingSelection,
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

    def write(self, selection: BriefingSelection, issue_date: str) -> WrittenBriefing:
        answer = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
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
                 selection: BriefingSelection, images: Optional[object] = None) -> None:
        super().__init__(config, database_url='unused', store=None, mail_store=None, feed_source_ids=[],
                         writer=writer, sender=sender, images=images)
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
