"""'Since then' — the feed articles that came after the weekly edition's stories, found with each story's own
embedding: the window, the floor, what the week already shows, the nearer story, the cap and the numbering."""
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from finiexragengine.core.digest.since_then import since_then_candidates
from finiexragengine.types.article_types import Article, ScoredArticle
from finiexragengine.types.config_types.briefing_types import BriefingSinceThenConfig
from finiexragengine.types.digest_types import BriefingItem, BriefingSelection

UTC = timezone.utc
_UNTIL = datetime(2026, 12, 5, 7, 0, tzinfo=UTC)


def _article(article_id: str, published: datetime, source: str = 'wire') -> Article:
    return Article(article_id=article_id, source_id=source, source_weight=1.0,
                   url=f'https://{source}.test/{article_id}', title=f'{article_id} headline',
                   summary=f'{article_id} summary.', language='en', published_at=published, fetched_at=published)


class _Store:
    """Embeddings by id, and for each story vector the hits it returns; every query is recorded."""

    def __init__(self, vectors: Dict[str, List[float]], hits: Dict[float, List[Tuple[Article, float]]]) -> None:
        self.vectors, self.hits = vectors, hits
        self.queries: List[Tuple[datetime, Optional[datetime], Optional[Sequence[str]], int]] = []

    def embeddings_by_id(self, article_ids: Sequence[str]) -> Dict[str, List[float]]:
        return {article_id: self.vectors[article_id] for article_id in article_ids if article_id in self.vectors}

    def query(self, vector: List[float], top_k: int, since: datetime, min_importance: Optional[int] = None,
              until: Optional[datetime] = None, exclude_source_ids: Optional[Sequence[str]] = None,
              only_source_ids: Optional[Sequence[str]] = None) -> List[ScoredArticle]:
        self.queries.append((since, until, only_source_ids, top_k))
        return [ScoredArticle(article=article, distance=round(1.0 - similarity, 4), embedding=[])
                for article, similarity in self.hits.get(vector[0], [])]


def _story(name: str, sent: datetime, matched: Sequence[str] = (), link: Optional[str] = None) -> BriefingItem:
    return BriefingItem(headline=f'{name} headline', facts=f'{name} facts.', source_name='Paper', sent_at=sent,
                        article_id=name, matched_ids=list(matched), link=link)


def test_later_articles_come_after_each_story_nearest_first_and_are_numbered_across_the_edition():
    monday, wednesday = _UNTIL - timedelta(days=5), _UNTIL - timedelta(days=3)
    friday_late = _UNTIL - timedelta(hours=6)            # its window would open after the slot: not looked up
    rates = _story('rates', monday, matched=['retold'], link='https://wire.test/linked')
    summit = _story('summit', wednesday)
    merger = _story('merger', friday_late)
    orphan = _story('orphan', monday)                    # the corpus holds no embedding for it
    selection = BriefingSelection(since=_UNTIL - timedelta(days=7), until=_UNTIL, stories=9,
                                  top=[rates, summit, merger], tech=[orphan])
    later = lambda name, hours, source='wire': _article(name, monday + timedelta(hours=hours), source)  # noqa: E731
    store = _Store({'rates': [1.0], 'summit': [2.0], 'merger': [3.0]}, {
        1.0: [(later('decision', 50), 0.71), (later('reaction', 30), 0.62), (later('drift', 40), 0.56),
              (later('faint', 60), 0.40),                   # under the floor
              (later('retold', 20), 0.83),                  # a matched article of the week: already shown
              (_article('linked', monday + timedelta(hours=20)), 0.80),   # the story's own link
              (later('paywalled', 44, 'closed'), 0.70),     # a source never named
              (later('shared', 70), 0.58)],                 # nearer to the summit
        2.0: [(later('shared', 70), 0.66)]})
    config = BriefingSinceThenConfig(enabled=True, min_similarity=0.55, per_story=3, after_hours=12)

    found, looked = since_then_candidates(selection, store, ['wire', 'closed'], config, unlinked_sources=['closed'])

    # Two stories looked up: the merger's window is empty, the orphan has no vector.
    assert looked == 2
    assert [(since, until, feeds) for since, until, feeds, _top_k in store.queries] == [
        (monday + timedelta(hours=12), _UNTIL, ['wire', 'closed']),
        (wednesday + timedelta(hours=12), _UNTIL, ['wire', 'closed'])]
    assert store.queries[0][3] == 9                      # room to spare for what is dropped
    # The rates story keeps its three nearest, the shared article goes to the nearer summit; numbered in order.
    assert [(c.n, c.story, c.article_id, c.similarity) for c in found] == [
        (0, 0, 'decision', 0.71), (1, 0, 'reaction', 0.62), (2, 0, 'drift', 0.56), (3, 1, 'shared', 0.66)]
    assert found[0].title == 'decision headline' and found[0].summary == 'decision summary.'
    assert found[0].url == 'https://wire.test/decision'


def test_the_cap_keeps_the_nearest_and_no_story_means_no_query():
    monday = _UNTIL - timedelta(days=5)
    selection = BriefingSelection(since=_UNTIL - timedelta(days=7), until=_UNTIL, stories=1,
                                  top=[_story('rates', monday)])
    hits = [(_article(f'a{index}', monday + timedelta(hours=20 + index)), 0.6 + index / 100) for index in range(5)]
    store = _Store({'rates': [1.0]}, {1.0: hits})
    found, looked = since_then_candidates(selection, store, ['wire'], BriefingSinceThenConfig(per_story=2))
    assert looked == 1 and [c.article_id for c in found] == ['a4', 'a3']
    empty = BriefingSelection(since=_UNTIL - timedelta(days=7), until=_UNTIL, stories=0)
    assert since_then_candidates(empty, _Store({}, {}), ['wire'], BriefingSinceThenConfig()) == ([], 0)
