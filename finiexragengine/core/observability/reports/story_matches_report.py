"""Story matches — every newsletter story of a window against the fast feeds and the engine (the operator's
briefing, step 1).

Per story: its nearest feed articles within the window around its sending time, which of them count as the
same story at the threshold, when the feeds had it first and how far ahead of the newsletter that was, and
the engine's first reaction — a citation inside a breaking episode, a quiet citation, or none. Per sender:
how many of its stories the feeds carried, how many the engine reacted to, and the median lead.

The threshold is declared, never inferred: until a measurement fixes it, the rendered line says so. Read-only,
no spend — the stories are already articles with embeddings.
"""
from datetime import datetime, timezone
from typing import List, Optional, Sequence

from finiexragengine.core.digest.story_matcher import StoryMatcher, sender_rows
from finiexragengine.core.mail.mail_store import MailStore
from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.types.digest_types import AppCatch, StoryMatch, StoryMatchReport


def build_story_matches_report(database_url: str, store: PgVectorStore, *, mail_source_ids: Sequence[str],
                               feed_source_ids: Sequence[str], since: Optional[datetime],
                               until: Optional[datetime] = None, threshold: float, top_k: int, hours: int,
                               since_label: str = '14d') -> StoryMatchReport:
    until = until or datetime.now(timezone.utc)
    since = since or datetime(1970, 1, 1, tzinfo=timezone.utc)
    report = StoryMatchReport(since_label=since_label, since=since, until=until, threshold=threshold,
                              top_k=top_k, hours=hours, mail_sources=sorted(mail_source_ids),
                              feed_sources=len(feed_source_ids))
    mail = MailStore(database_url)
    if not mail.tables_exist():
        report.tables_missing = True
        return report
    matcher = StoryMatcher(database_url, store, mail)
    report.stories = matcher.match(mail_source_ids, feed_source_ids, since, until,
                                   threshold=threshold, top_k=top_k, hours=hours)
    report.envelopes_read = matcher.envelopes_read
    report.senders = sender_rows(report.stories)
    return report


def _reaction(catch: Optional[AppCatch], sent_at: datetime) -> str:
    if catch is None:
        return 'app: none'
    kind = 'episode' if catch.episode_id else 'cited'
    ahead = (sent_at - catch.at).total_seconds() / 3600
    return (f'app: {kind} {catch.at:%d.%m %H:%M} {catch.pipeline_id} {catch.symbol} '
            f'({ahead:+.1f} h before the mail)')


def _story_line(match: StoryMatch) -> str:
    if match.matched:
        first = f'first {match.first_seen:%d.%m %H:%M} ({match.lead_hours:+.1f} h)'
    else:
        best = f'{match.candidates[0].similarity:.2f}' if match.candidates else '—'
        first = f'unmatched (best {best})'
    return (f' {match.sent_at:%d.%m %H:%M} {match.sender.split("@")[0][:16]:16} {match.headline[:58]:58} '
            f'| feeds {len(match.matched)} · {first} · {_reaction(match.app, match.sent_at)}')


def format_story_matches_report(report: StoryMatchReport, *, story_lines: int = 40) -> str:
    if report.tables_missing:
        return f'story matches · {report.since_label} · no mail tables here (migration 020 not applied)'
    head = (f'story matches · {report.since_label} · {len(report.stories)} stories · threshold '
            f'similarity ≥ {report.threshold:.2f} (declared, not yet calibrated) · top {report.top_k} '
            f'within ±{report.hours} h · {report.feed_sources} feed sources · '
            f'{report.envelopes_read} envelopes read')
    if not report.stories:
        return head + '\nno newsletter stories in the window'
    lines: List[str] = [head, f"{'sender':40} {'stories':>7} {'matched':>8} {'app':>5} {'median lead':>12}"]
    for row in report.senders:
        lead = f"{row['median_lead_hours']:+.1f} h" if row['median_lead_hours'] is not None else '—'
        lines.append(f"{str(row['sender'])[:40]:40} {row['stories']:>7} {row['matched']:>8} "
                     f"{row['with_app']:>5} {lead:>12}")
    matched = sum(1 for match in report.stories if match.matched)
    reacted = sum(1 for match in report.stories if match.app is not None)
    in_episode = sum(1 for match in report.stories if match.app is not None and match.app.episode_id)
    lines.append(f'total: {len(report.stories)} stories · {matched} matched · {reacted} with an app '
                 f'reaction ({in_episode} inside an episode)')
    shown = report.stories[-story_lines:]
    lines.append(f'the newest {len(shown)} stories:')
    lines.extend(_story_line(match) for match in shown)
    lines.append('lead = hours the feeds had the story before the newsletter · app: episode = cited inside a '
                 'breaking episode, cited = cited outside one')
    return '\n'.join(lines)
