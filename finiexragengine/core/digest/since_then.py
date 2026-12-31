"""'Since then' — the feed articles that came after the weekly edition's stories.

A weekly story is a newsletter's telling, matched to the feed articles around it (`story_matcher.py`). What became
of it lies later: in the days after, the feeds carry a development, a reaction, or a retelling — and next to them
news that merely shares a company or a word. This module finds the candidates with each story's own embedding, in a
window that opens `after_hours` after the story and closes at the edition's slot. Nothing is embedded again and
nothing is spent.

Similarity cannot tell those kinds apart: on one corpus a retelling scored 0.69–0.80, a real follow-up 0.60–0.67 and
another story about the same company 0.57–0.68. So the code only finds and numbers the candidates; the writer tells
the kinds apart and names the ones its second correspondent used, and the code checks those names
(`briefing_writer.complete_weekly`).
"""
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Protocol, Sequence, Tuple

from finiexragengine.types.article_types import Article, ScoredArticle
from finiexragengine.types.config_types.briefing_types import BriefingSinceThenConfig
from finiexragengine.types.digest_types import BriefingSelection, SinceThenCandidate


class LaterArticles(Protocol):
    """The two reads the search needs from the vector store."""

    def embeddings_by_id(self, article_ids: Sequence[str]) -> Dict[str, List[float]]: ...

    def query(self, vector: List[float], top_k: int, since: datetime,
              min_importance: Optional[int] = None,
              until: Optional[datetime] = None,
              exclude_source_ids: Optional[Sequence[str]] = None,
              only_source_ids: Optional[Sequence[str]] = None) -> List[ScoredArticle]: ...


def since_then_candidates(selection: BriefingSelection, store: LaterArticles, feed_source_ids: Sequence[str],
                          config: BriefingSinceThenConfig,
                          unlinked_sources: Sequence[str] = ()) -> Tuple[List[SinceThenCandidate], int]:
    """The later feed articles of the week's stories, and how many stories were looked up.

    A story is looked up when the corpus holds its embedding and its window `[sent_at + after_hours, until)` is not
    empty. A hit counts at `min_similarity` or nearer; it is dropped when any story of the week already shows it
    (a matched article, or the story's link), and when its source is never named (`unlinked_sources`). An article
    near two stories goes to the nearer one. Each story keeps its `per_story` nearest, and the candidates are
    numbered across the edition in story order, nearest first within a story."""
    items = selection.numbered()
    vectors = store.embeddings_by_id([item.article_id for item in items if item.article_id])
    shown = {article_id for item in items for article_id in item.matched_ids}
    links = {item.link for item in items if item.link}
    unnamed = set(unlinked_sources)
    feeds = list(feed_source_ids)
    nearest: Dict[str, Tuple[float, int, Article]] = {}
    looked = 0
    for index, item in enumerate(items):
        vector = vectors.get(item.article_id) if item.article_id else None
        if vector is None or item.sent_at is None:
            continue
        since = item.sent_at + timedelta(hours=config.after_hours)
        if since >= selection.until:
            continue
        looked += 1
        # Fetched with room to spare: the story's own matched articles can fall inside the window and are dropped.
        for hit in store.query(vector, config.per_story * 3, since=since, until=selection.until,
                               only_source_ids=feeds):
            article = hit.article
            similarity = round(1.0 - hit.distance, 4)
            if (similarity < config.min_similarity or article.article_id in shown or article.url in links
                    or article.source_id in unnamed or not article.url.startswith('http')):
                continue
            held = nearest.get(article.article_id)
            if held is None or similarity > held[0]:
                nearest[article.article_id] = (similarity, index, article)

    by_story: Dict[int, List[Tuple[float, Article]]] = {}
    for similarity, index, article in nearest.values():
        by_story.setdefault(index, []).append((similarity, article))
    found: List[SinceThenCandidate] = []
    for index in sorted(by_story):
        ranked = sorted(by_story[index], key=lambda pair: (-pair[0], pair[1].published_at))[:config.per_story]
        for similarity, article in ranked:
            found.append(SinceThenCandidate(
                n=len(found), story=index, article_id=article.article_id, title=article.title,
                source_id=article.source_id, url=article.url, published_at=article.published_at,
                similarity=similarity, summary=article.summary or ''))
    return found, looked
