"""Integration tests for PgVectorStore — idempotency, recency, ordering, importance.

Skipped when psycopg/pgvector or a reachable PostgreSQL is missing, so the suite stays green
everywhere. Runs against the canonical `articles` table in the isolated, migration-built test
schema (`clean_db`, ISSUE_14) — i.e. at the real 1536 dimensions the corpus actually uses, not a
toy width. `_vec` keeps the vectors readable by padding: the leading components carry the
geometry, so the cosine relationships these tests assert on are unchanged.
"""
from datetime import datetime, timedelta, timezone
from typing import List

import psycopg
import pytest

from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.types.article_types import Article, NeighbourCount
from finiexragengine.types.config_types.app_config_types import VectorStoreConfig

_DIMS = 1536
_TABLE = 'articles'
_BASE = datetime(2026, 4, 27, 12, 0, tzinfo=timezone.utc)


def _vec(*leading: float) -> List[float]:
    """A full-width embedding whose meaning lives in its first components."""
    return list(leading) + [0.0] * (_DIMS - len(leading))


def _article(article_id: str, published_at: datetime, source_id: str = 's') -> Article:
    return Article(
        article_id=article_id, source_id=source_id, source_weight=1.0,
        url=f'https://example.test/{article_id}', title=f'title-{article_id}',
        summary='summary', language='en', published_at=published_at, fetched_at=_BASE)


@pytest.fixture
def store(clean_db: str) -> PgVectorStore:
    return PgVectorStore(VectorStoreConfig(), clean_db, dimensions=_DIMS,
                         embedding_model='test-embed')


def test_upsert_is_idempotent(store):
    arts = [_article('a', _BASE), _article('b', _BASE)]
    vecs = [_vec(1.0), _vec(0.0, 1.0)]
    assert store.upsert(arts, vecs) == 2
    assert store.upsert(arts, vecs) == 0  # conflicts skipped → idempotent


def test_query_recency_and_similarity_order(store):
    old = _BASE - timedelta(days=10)
    store.upsert(
        [_article('near', _BASE), _article('far', _BASE), _article('old', old)],
        [_vec(1.0), _vec(0.0, 1.0), _vec(1.0)],
    )
    result = store.query(_vec(1.0), top_k=10, since=_BASE - timedelta(days=1))
    ids = [hit.article.article_id for hit in result]
    assert 'old' not in ids          # recency lower bound excludes the stale article
    assert ids[0] == 'near'          # identical vector → most similar first
    assert result[0].distance <= result[1].distance      # cosine distance, ascending
    assert result[0].embedding == _vec(1.0)              # stored embedding round-trips
    assert result[0].importance is None                  # tag populated later by #11


def test_excluded_sources_never_come_back_and_the_slot_is_refilled(store):
    # A declared-scope set's articles are filtered in the scan itself: the nearest article is
    # excluded, and top_k=2 is still filled from what remains rather than returning one result.
    store.upsert([_article('scoped', _BASE, source_id='wn_feed'),
                  _article('shared-1', _BASE, source_id='cointelegraph'),
                  _article('shared-2', _BASE, source_id='coindesk')],
                 [_vec(1.0), _vec(0.9, 0.1), _vec(0.8, 0.2)])
    since = _BASE - timedelta(days=1)
    assert [h.article.article_id for h in store.query(_vec(1.0), 2, since)] == [
        'scoped', 'shared-1']
    assert [h.article.article_id for h in store.query(
        _vec(1.0), 2, since, exclude_source_ids=['wn_feed'])] == ['shared-1', 'shared-2']
    # An empty list filters nothing — the same answer as no argument at all.
    assert len(store.query(_vec(1.0), 3, since, exclude_source_ids=[])) == 3


def test_only_sources_restrict_the_scan_and_the_limit_counts_only_them(store):
    # The set section asks its feeds alone: a nearer article from another source can never take
    # one of its slots, and the exclusion still applies on top.
    store.upsert([_article('crypto-near', _BASE, source_id='cointelegraph'),
                  _article('set-1', _BASE, source_id='set_feed_1'),
                  _article('set-2', _BASE, source_id='set_feed_2'),
                  _article('set-3', _BASE, source_id='set_feed_2')],
                 [_vec(1.0), _vec(0.9, 0.1), _vec(0.8, 0.2), _vec(0.7, 0.3)])
    since = _BASE - timedelta(days=1)
    assert [h.article.article_id for h in store.query(
        _vec(1.0), 2, since, only_source_ids=['set_feed_1', 'set_feed_2'])] == ['set-1', 'set-2']
    assert [h.article.article_id for h in store.query(
        _vec(1.0), 3, since, only_source_ids=['set_feed_1', 'set_feed_2'],
        exclude_source_ids=['set_feed_1'])] == ['set-2', 'set-3']
    # An empty list is "no source", never "every source".
    assert store.query(_vec(1.0), 3, since, only_source_ids=[]) == []


def test_query_min_importance_excludes_null(store):
    # upsert leaves importance NULL (populated later by #11) → filtered out when required
    store.upsert([_article('a', _BASE)], [_vec(1.0)])
    result = store.query(_vec(1.0), top_k=10,
                         since=_BASE - timedelta(days=1), min_importance=2)
    assert result == []


def test_count_neighbors_within_window_and_distance(store):
    # The breaking detector's cluster probe (ISSUE_11): near copies within the window count;
    # a dissimilar article and a stale one do not. Both measures come back (ISSUE_106) — here the
    # two neighbours share one feed, which is exactly the case the article count cannot see.
    old = _BASE - timedelta(days=10)
    store.upsert(
        [_article('n1', _BASE), _article('n2', _BASE),
         _article('far', _BASE), _article('old', old)],
        [_vec(1.0), _vec(1.0),
         _vec(0.0, 1.0), _vec(1.0)],
    )
    count = store.count_neighbors(_vec(1.0),
                                  since=_BASE - timedelta(days=1), max_distance=0.1)
    assert count.articles == 2   # n1 + n2 (distance 0); far excluded (distance 1), old (window)
    assert count.feeds == 1      # ...and both came from the same feed
    assert count.duplication == 2.0


def test_count_neighbors_counts_distinct_feeds_and_scopes_to_the_ones_asked_for(store):
    """The two halves of ISSUE_106's defect, in one fixture.

    Three identical vectors from three feeds is corroboration; the same three with one feed left
    out of `source_ids` is a smaller neighbourhood, because a set's threshold must be measured
    against that set's own feeds. Without the scope, `articles` being one table for every source
    set let a macro story carried elsewhere inflate this set's count.
    """
    store.upsert(
        [_article('a', _BASE, source_id='coindesk'),
         _article('b', _BASE, source_id='decrypt'),
         _article('c', _BASE, source_id='theblock')],
        [_vec(1.0), _vec(1.0), _vec(1.0)],
    )
    since = _BASE - timedelta(days=1)

    everything = store.count_neighbors(_vec(1.0), since=since, max_distance=0.1)
    assert (everything.articles, everything.feeds) == (3, 3)

    scoped = store.count_neighbors(_vec(1.0), since=since, max_distance=0.1,
                                   source_ids={'coindesk', 'decrypt'})
    assert (scoped.articles, scoped.feeds) == (2, 2), 'the third feed leaked past the scope'


def test_an_empty_neighbourhood_reports_no_duplication_rather_than_dividing_by_zero(store):
    empty = store.count_neighbors(_vec(1.0), since=_BASE - timedelta(days=1), max_distance=0.1)

    assert (empty.articles, empty.feeds) == (0, 0)
    assert empty.duplication is None


def test_flag_candidates_sets_tier_flag_and_timestamp(store, clean_db):
    # ISSUE_11: flagging stamps importance + breaking_candidate + flagged_at, idempotently.
    store.upsert([_article('a', _BASE)], [_vec(1.0)])
    assert store.flag_candidates(['a'], importance=3, breaking=True) == 1
    # importance now satisfies the deep-tier filter that a NULL failed above
    result = store.query(_vec(1.0), top_k=10,
                         since=_BASE - timedelta(days=1), min_importance=2)
    assert [hit.article.article_id for hit in result] == ['a']
    assert result[0].importance == 3
    with psycopg.connect(clean_db) as conn, conn.cursor() as cur:
        cur.execute(f'SELECT breaking_candidate, flagged_at FROM {_TABLE} '
                    'WHERE article_id = %s', ('a',))
        breaking, flagged_at = cur.fetchone()
    assert breaking is True and flagged_at is not None


def test_flag_candidates_nonexistent_id_is_noop(store):
    assert store.flag_candidates(['ghost'], importance=3, breaking=True) == 0


def test_a_cluster_flag_records_its_evidence_and_a_keyword_flag_does_not(store, clean_db):
    """ISSUE_106: the neighbourhood is written only where the cluster path produced the verdict.

    A keyword flag leaves both columns NULL rather than writing 0 — 0 would claim an empty
    neighbourhood was measured when none was consulted, which is the same distinction
    `detection_trigger` draws between a category and an absence.
    """
    store.upsert([_article('cluster', _BASE), _article('kw', _BASE)], [_vec(1.0), _vec(1.0)])

    store.flag_candidates(['cluster'], importance=2, breaking=False, trigger='cluster',
                          neighbours=NeighbourCount(articles=4, feeds=3))
    store.flag_candidates(['kw'], importance=3, breaking=True, trigger='keyword')

    with psycopg.connect(store._database_url) as conn, conn.cursor() as cur:
        cur.execute('SELECT article_id, detection_trigger, cluster_articles, cluster_feeds '
                    'FROM articles ORDER BY article_id')
        rows = {row[0]: row[1:] for row in cur.fetchall()}

    assert rows['cluster'] == ('cluster', 4, 3)
    assert rows['kw'] == ('keyword', None, None)


def test_a_keyword_flag_records_its_vocabulary_and_a_cluster_flag_does_not(store, clean_db):
    """Migration 014 — the mirror of the test above, written against the real column.

    The unit tests prove the detector *passes* the terms; this proves the store *stores* them:
    psycopg adapting a Python list to `TEXT[]`, a multi-word term surviving intact, and the clause
    staying out of the statement when no vocabulary is supplied.
    """
    store.upsert([_article('kw', _BASE), _article('cluster', _BASE)], [_vec(1.0), _vec(1.0)])

    store.flag_candidates(['kw'], importance=3, breaking=True, trigger='keyword',
                          keywords=('monetary policy decisions', 'SEC'))
    store.flag_candidates(['cluster'], importance=2, breaking=False, trigger='cluster',
                          neighbours=NeighbourCount(articles=4, feeds=3))

    with psycopg.connect(store._database_url) as conn, conn.cursor() as cur:
        cur.execute('SELECT article_id, detection_keywords FROM articles ORDER BY article_id')
        rows = dict(cur.fetchall())

    # Order is preserved and a term containing spaces is one element, not three.
    assert rows['kw'] == ['monetary policy decisions', 'SEC']
    assert rows['cluster'] is None


def test_a_later_pass_by_the_other_path_never_erases_a_recorded_vocabulary(store, clean_db):
    """`None` leaves the column untouched — the same rule `trigger` follows.

    A re-flag is idempotent by design (the detector re-scores a known cluster every pass), so a
    cluster flag arriving after a keyword flag must not blank the evidence that explained the
    original one.
    """
    store.upsert([_article('a', _BASE)], [_vec(1.0)])
    store.flag_candidates(['a'], importance=3, breaking=True, trigger='keyword',
                          keywords=('hack',))
    store.flag_candidates(['a'], importance=3, breaking=True, trigger='cluster',
                          neighbours=NeighbourCount(articles=5, feeds=5))

    with psycopg.connect(store._database_url) as conn, conn.cursor() as cur:
        cur.execute('SELECT detection_trigger, detection_keywords, cluster_feeds '
                    'FROM articles WHERE article_id = %s', ('a',))
        trigger, keywords, feeds = cur.fetchone()

    assert (trigger, keywords, feeds) == ('cluster', ['hack'], 5)


def test_the_embeddings_of_chosen_articles_by_id_or_title_inside_the_window_and_sources(store):
    """The briefing's memory reads only the stories recent issues showed, named by id or by exact title."""
    store.upsert([_article('shown', _BASE, source_id='inbox'), _article('by-title', _BASE, source_id='inbox'),
                  _article('other', _BASE, source_id='inbox'), _article('feed', _BASE, source_id='feed'),
                  _article('late', _BASE + timedelta(days=2), source_id='inbox')],
                 [_vec(1.0), _vec(0.0, 1.0), _vec(0.5, 0.5), _vec(0.0, 0.0, 1.0), _vec(1.0)])
    since, until = _BASE - timedelta(days=1), _BASE + timedelta(days=1)
    found = store.embeddings_of(['inbox'], since, until, ['shown', 'feed', 'late'], ['title-by-title'])
    assert found == [_vec(0.0, 1.0), _vec(1.0)]          # by time, then id; not the feed's, not a later one
    assert store.embeddings_of(['inbox'], since, until, []) == []
    assert store.embeddings_of([], since, until, ['shown']) == []


def test_the_embeddings_of_given_articles_by_id_whatever_their_source_or_time(store):
    """The weekly edition looks for what came after each story with the story's own vector: one read by id."""
    store.upsert([_article('rates', _BASE, source_id='inbox'), _article('chip', _BASE + timedelta(days=3), 'feed')],
                 [_vec(1.0), _vec(0.0, 1.0)])
    assert store.embeddings_by_id(['rates', 'chip', 'unknown']) == {'rates': _vec(1.0), 'chip': _vec(0.0, 1.0)}
    assert store.embeddings_by_id([]) == {}
