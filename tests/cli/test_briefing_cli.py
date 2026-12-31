"""`briefing_cli` — the switch that opens a field report is for a preview or a test send only (#145)."""
import sys
from typing import Any, Dict, List

import pytest

from finiexragengine.cli import briefing_cli
from finiexragengine.types.digest_types import BriefingRunResult


class _Job:
    def __init__(self) -> None:
        self.runs: List[Dict[str, Any]] = []

    def run(self, now: object, **options: Any) -> BriefingRunResult:
        self.runs.append(options)
        return BriefingRunResult(briefing_id='test', slot='2026-12-01', skipped='nothing in the window')


def _main(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> _Job:
    job = _Job()
    monkeypatch.setenv('DATABASE_URL', 'postgresql://unused')
    monkeypatch.setattr(briefing_cli, 'AppConfigManager', lambda: None)
    monkeypatch.setattr(briefing_cli, 'build_briefing_job', lambda manager, url, briefing: job)
    monkeypatch.setattr(sys, 'argv', ['briefing_cli', '--briefing', 'test', *arguments])
    briefing_cli.main()
    return job


def test_a_field_report_is_forced_open_for_a_preview_or_a_test_send_never_for_the_recipients(
        monkeypatch: pytest.MonkeyPatch) -> None:
    assert _main(monkeypatch, '--co-report').runs[0]['co_report'] is True
    test_send = _main(monkeypatch, '--send', '--to', 'tester@example.test', '--co-report').runs[0]
    assert test_send['co_report'] is True and test_send['record'] is False
    assert _main(monkeypatch, '--send').runs[0]['co_report'] is False
    with pytest.raises(SystemExit) as refused:
        _main(monkeypatch, '--send', '--co-report')
    assert refused.value.code == 2
