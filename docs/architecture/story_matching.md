# Story matching — curated newsletter stories as the reference for the feeds and the engine

A curated e-mail newsletter (#138) is late but confirmed: an editor chose each story. The feeds are early but
unfiltered, and the pipelines cite what they retrieve from them. Matching the one to the other answers three
questions the engine cannot answer about itself:

- **when** a confirmed story first reached the corpus, and how many hours ahead of the newsletter that was;
- **whether** a pipeline cited it at all;
- **whether** that citation came inside a breaking episode.

It is the measuring stick for the detector (hit, missed, false alarm), the basis for calibrating feeds (hit
rate, coverage, lead time — the first data-based check of the hand-set source weights), and the building
block of the briefing that puts the curated story and the engine's reaction side by side (`briefing.md`).

## Anchored, not clustered

News aggregators group a whole corpus into stories by embedding similarity inside a time window. Clustering
the whole corpus is the part a 2026-09-07 measurement found weak here: no similarity setting produced
cross-feed corroboration for a set. So the matcher never clusters. The curated story is the centre, and only
its own nearest neighbours are looked up.

```
newsletter story (an article with its own embedding, published_at = the mail's Date)
  └─ PgVectorStore.query(its embedding, top_k, ±hours around the Date, only the non-mail sources)
       → candidates with similarity = 1 − cosine distance
       └─ at or above the threshold → matched; the earliest published_at = first seen; lead = Date − first seen
            └─ envelope rows whose sources[] cite a matched article (one UTC day per read)
                 → the first reaction: a row inside a breaking episode first, else the earliest citation
```

No spend: the stories are stored as articles with their embeddings (`core/mail/story_articles.py`), every
feed article has one, and the citations are in the envelopes. One vector query per story; the envelope walk
keeps only the rows that cite a candidate.

## Units

- `core/digest/story_matcher.py` — the matcher; its DB-free parts (`collect_catches`, `first_reaction`,
  `summarise`, `latest_versions`, `mail_message_id`) are tested without a database.
- `PgVectorStore.articles_between` — the starting read: articles of chosen sources in a window, with their
  embeddings.
- `MailStore.message_index` — from a story's `mail://<source>/<message-id>#<index>` locator back to the sender
  and subject.
- `core/observability/reports/story_matches_report.py` — the report (catalog entry `story_matches`).

## The threshold is declared, never inferred

`reports.story_matches.threshold` (default 0.60) is a declared value. It is fixed by a judged sample — pairs
around the threshold judged "same story / not" — and checked once on a second window; until then the report's
head line says it is not calibrated. `top_k` (3) and `hours` (24) are configuration too.

## What it does not do

It does not decide what a newsletter story means for a market, and it changes no pipeline's evidence: it reads
articles and envelopes, never prices, and no pipeline configuration — so no fingerprint moves.
