"""The `story_matches` report — its parameters and its rendering (the operator's briefing, step 1)."""
from datetime import datetime, timedelta, timezone

from finiexragengine.core.observability.reports.report_catalog import resolve
from finiexragengine.core.observability.reports.story_matches_report import format_story_matches_report
from finiexragengine.types.config_types.report_config_types import ReportsConfig
from finiexragengine.types.digest_types import AppCatch, StoryMatch, StoryMatchReport, StoryNeighbour

UTC = timezone.utc
_T = datetime(2026, 11, 24, 21, 15, tzinfo=UTC)


def test_the_threshold_is_declared_in_config_and_overridable_by_the_call():
    resolved = resolve('story_matches', ReportsConfig())
    assert resolved.params.options == {'window': '14d', 'threshold': 0.6, 'top_k': 3, 'hours': 24}
    assert resolved.applied['threshold'].source == 'config'
    override = resolve('story_matches', ReportsConfig(), {'threshold': 0.7, 'window': '7d'})
    assert override.params.options['threshold'] == 0.7
    assert override.applied['threshold'].source == 'request'
    assert override.params.window_label == '7d'


def test_a_database_without_the_mail_tables_answers_honestly():
    text = format_story_matches_report(StoryMatchReport(since_label='14d', tables_missing=True))
    assert 'no mail tables here' in text


def test_the_rendering_counts_every_story_and_says_the_threshold_is_uncalibrated():
    near = StoryNeighbour('a1', 'feed_a', 'Feed title', 'https://feed.test/a1', _T - timedelta(hours=10), 0.82)
    caught = AppCatch('stream_a', 'AAAUSD', _T - timedelta(hours=9), episode_id='stream_a:Coin:2026-11-24T12:15:00Z')
    stories = [
        StoryMatch('s1', 'news@sender.test', '', 'A story the feeds had', _T, [near], [near],
                   _T - timedelta(hours=10), 10.0, caught),
        StoryMatch('s2', 'news@sender.test', '', 'A story nobody carried', _T, [], [], None, None, None),
    ]
    report = StoryMatchReport(since_label='14d', threshold=0.6, top_k=3, hours=24, feed_sources=12,
                              envelopes_read=40, stories=stories,
                              senders=[{'sender': 'news@sender.test', 'stories': 2, 'matched': 1, 'with_app': 1,
                                        'median_lead_hours': 10.0}])
    text = format_story_matches_report(report)
    assert 'threshold similarity ≥ 0.60 (declared, not yet calibrated)' in text
    assert 'total: 2 stories · 1 matched · 1 with an app reaction (1 inside an episode)' in text
    assert 'app: episode 24.11 12:15 stream_a AAAUSD (+9.0 h before the mail)' in text
    assert 'unmatched (best —)' in text
