"""The story matcher — a newsletter story against the fast feeds and the engine (the operator's briefing, step 1).

The pure parts are tested without a database: the locator parse, the version dedup, the citation walk, the
first reaction and the threshold verdict. One integration test runs the whole match against the migration-built
test schema (`clean_db`) at the corpus's real 1536 dimensions, with neutral names throughout.
"""
import json
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import psycopg
import pytest

from finiexragengine.core.digest.story_matcher import (
    StoryMatcher,
    collect_catches,
    episode_start,
    first_reaction,
    latest_versions,
    mail_message_id,
    sender_rows,
    summarise,
)
from finiexragengine.core.mail.story_articles import story_url
from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.types.article_types import Article, EmbeddedArticle
from finiexragengine.types.config_types.app_config_types import VectorStoreConfig
from finiexragengine.types.digest_types import AppCatch, StoryNeighbour

UTC = timezone.utc
_T = datetime(2026, 11, 24, 21, 15, tzinfo=UTC)          # the newsletter's sending time
_DIMS = 1536


def _vec(*leading: float) -> List[float]:
    return list(leading) + [0.0] * (_DIMS - len(leading))


def _article(article_id: str, url: str, published_at: datetime, source_id: str = 'feed_a',
             fetched_at: datetime = _T) -> Article:
    return Article(article_id=article_id, source_id=source_id, source_weight=1.0, url=url,
                   title=f'title {article_id}', summary='facts', language='en',
                   published_at=published_at, fetched_at=fetched_at)


def _neighbour(article_id: str, similarity: float, published_at: datetime,
               catches: Optional[List[AppCatch]] = None) -> StoryNeighbour:
    return StoryNeighbour(article_id=article_id, source_id='feed_a', title=article_id, url=f'https://x.test/{article_id}',
                          published_at=published_at, similarity=similarity, catches=list(catches or []))


def test_the_message_id_is_read_back_from_a_story_locator():
    assert mail_message_id(story_url('inbox', '<abc@host.test>', 3)) == 'abc@host.test'
    assert mail_message_id('mail://inbox/a/b#c@host.test#0') == 'a/b#c@host.test'   # '/' and '#' inside the id
    assert mail_message_id('https://example.test/story') is None
    assert mail_message_id('mail://inbox/no-index') is None


def test_a_re_extracted_story_counts_once_in_its_newest_version():
    url = story_url('inbox', '<m@x>', 0)
    old = EmbeddedArticle(_article('v1', url, _T, 'inbox', fetched_at=_T), _vec(1.0))
    new = EmbeddedArticle(_article('v2', url, _T, 'inbox', fetched_at=_T + timedelta(days=1)), _vec(1.0))
    other = EmbeddedArticle(_article('o', story_url('inbox', '<m@x>', 1), _T, 'inbox'), _vec(0.0, 1.0))
    assert [item.article.article_id for item in latest_versions([new, other, old])] == ['v2', 'o']


def test_the_citation_walk_keeps_only_wanted_articles_and_dates_the_episode():
    episode = 'stream_a:Coin Query:2026-11-24T11:30:00Z'
    rows = [
        ('stream_a', {'timestamp': '2026-11-24T11:30:00Z', 'result': [
            {'symbol': 'AAAUSD', 'urgency': 0.9, 'is_breaking': True, 'breaking_episode_id': episode,
             'sources': [{'article_id': 'wanted'}, {'article_id': 'other'}]}]}),
        ('stream_a', {'timestamp': '2026-11-24T10:00:00Z', 'result': [
            {'symbol': 'AAAUSD', 'urgency': 0.2, 'sources': [{'article_id': 'wanted'}]}]}),
        ('stream_b', 'not a dict'),
        ('stream_b', {'timestamp': '2026-11-24T12:00:00Z', 'result': ['not a dict', {'sources': None}]}),
    ]
    catches = collect_catches(rows, {'wanted'})
    assert list(catches) == ['wanted']
    quiet, loud = catches['wanted']                       # oldest first
    assert (quiet.at.hour, quiet.episode_id, quiet.is_breaking) == (10, None, False)
    assert (loud.episode_id, loud.episode_start, loud.urgency) == (
        episode, datetime(2026, 11, 24, 11, 30, tzinfo=UTC), 0.9)
    assert episode_start('no stamp') is None


def test_an_episode_outranks_an_earlier_quiet_citation():
    quiet = AppCatch('stream_a', 'AAAUSD', _T - timedelta(hours=12))
    loud = AppCatch('stream_a', 'AAAUSD', _T - timedelta(hours=9), episode_id='e')
    reaction = first_reaction([_neighbour('a', 0.8, _T, [quiet]), _neighbour('b', 0.7, _T, [loud])])
    assert reaction == loud
    assert first_reaction([_neighbour('a', 0.8, _T, [quiet])]) == quiet
    assert first_reaction([_neighbour('a', 0.8, _T)]) is None


def test_the_threshold_decides_what_counts_and_an_unmatched_candidate_says_nothing():
    story = EmbeddedArticle(_article('s', story_url('inbox', '<m@x>', 0), _T, 'inbox'), _vec(1.0))
    early_unmatched = _neighbour('far', 0.41, _T - timedelta(hours=30),
                                 [AppCatch('stream_a', 'AAAUSD', _T - timedelta(hours=30), episode_id='e')])
    matched = _neighbour('near', 0.83, _T - timedelta(hours=10, minutes=12))
    result = summarise(story, 'news@sender.test', 'subject', [matched, early_unmatched], threshold=0.6)
    assert [n.article_id for n in result.matched] == ['near']
    assert result.lead_hours == 10.2                       # the feeds were 10.2 h ahead of the mail
    assert result.app is None                              # a catch on an unmatched candidate does not count
    assert len(result.candidates) == 2                     # the judge still sees both


def test_the_sender_table_counts_and_takes_the_median_lead():
    story = EmbeddedArticle(_article('s', story_url('inbox', '<m@x>', 0), _T, 'inbox'), _vec(1.0))
    matches = [summarise(story, 'a@x', '', [_neighbour('n', 0.9, _T - timedelta(hours=h))], 0.6)
               for h in (2, 4, 9)]
    matches.append(summarise(story, 'a@x', '', [], 0.6))
    assert sender_rows(matches) == [{'sender': 'a@x', 'stories': 4, 'matched': 3, 'with_app': 0,
                                     'median_lead_hours': 4.0}]


def test_a_story_is_matched_to_the_feeds_and_to_the_stream_that_cited_them(clean_db):
    store = PgVectorStore(VectorStoreConfig(), clean_db, dimensions=_DIMS, embedding_model='test-embed')
    story_loc = story_url('inbox', '<m1@sender.test>', 0)
    store.upsert([
        _article('story', story_loc, _T, 'inbox'),
        _article('same', 'https://feed.test/same', _T - timedelta(hours=10), 'feed_a'),
        _article('unrelated', 'https://feed.test/other', _T - timedelta(hours=2), 'feed_a'),
        _article('too_old', 'https://feed.test/old', _T - timedelta(hours=40), 'feed_a'),
        _article('other_mail', story_url('inbox', '<m2@sender.test>', 0), _T - timedelta(hours=1), 'inbox'),
    ], [_vec(1.0), _vec(0.95, 0.05), _vec(0.0, 1.0), _vec(1.0), _vec(0.99, 0.01)])
    with psycopg.connect(clean_db) as conn:
        conn.execute("INSERT INTO mail_raw (mail_id, source_id, message_id, folder, sender, subject, sent_at, "
                     "verdict, text) VALUES ('k1', 'inbox', '<m1@sender.test>', 'INBOX', 'news@sender.test', "
                     "'The subject', %s, 'accepted', 'text')", (_T,))
        envelope = {'timestamp': (_T - timedelta(hours=9)).isoformat(), 'result': [
            {'symbol': 'AAAUSD', 'urgency': 0.9, 'is_breaking': True,
             'breaking_episode_id': 'stream_a:Coin:2026-11-24T12:15:00Z', 'sources': [{'article_id': 'same'}]}]}
        conn.execute("INSERT INTO outcomes (pipeline_id, ts, status, envelope) VALUES ('stream_a', %s, 'success', %s)",
                     (_T - timedelta(hours=9), json.dumps(envelope)))
        conn.commit()

    matcher = StoryMatcher(clean_db, store)
    matches = matcher.match(['inbox'], ['feed_a'], _T - timedelta(days=1), _T + timedelta(minutes=1),
                            threshold=0.6, top_k=3, hours=24)
    story = next(m for m in matches if m.article_id == 'story')
    assert (story.sender, story.subject) == ('news@sender.test', 'The subject')
    assert [n.article_id for n in story.candidates] == ['same', 'unrelated']   # never the mail, never outside ±24 h
    assert [n.article_id for n in story.matched] == ['same']
    assert story.lead_hours == 10.0
    assert story.app is not None and story.app.pipeline_id == 'stream_a' and story.app.episode_id
    assert matcher.envelopes_read == 1
    assert next(m for m in matches if m.article_id == 'other_mail').sender == 'unknown'   # no raw mail stored for it
