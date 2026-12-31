"""Briefing files through the three layers (the operator's briefing, step 2) — no DB, no API.

A deployment's own briefing lives in the private layer; the machine adds only its recipients and its switch, and a
label it does not name keeps its default.
"""
import json
from pathlib import Path

import pytest

from finiexragengine.configuration.briefing_registry import BriefingRegistry
from finiexragengine.configuration.override_report import format_override_report
from finiexragengine.exceptions.ragengine_errors import ConfigurationError

_PRIVATE = {
    'briefing_id': 'own', 'title': 'Own Briefing', 'timezone': 'Europe/Berlin', 'mail_source': 'inbox',
    'senders': [{'sender': 'daily@paper.test', 'name': 'Paper', 'priority': 2}],
    'labels': {'top': 'Die Wichtigsten', 'decimal': ','},
}


def _write(directory: Path, name: str, data: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(data), encoding='utf-8')


def test_the_machine_adds_recipients_and_the_switch_to_a_private_briefing(tmp_path):
    public, private, machine = tmp_path / 'configs', tmp_path / 'private', tmp_path / 'user'
    _write(public, 'example.json', {'briefing_id': 'example'})
    _write(private, 'own.json', _PRIVATE)
    _write(machine, 'own.json', {'enabled': True, 'recipients': ['reader@example.test']})
    registry = BriefingRegistry(public, machine, private)
    registry.load()
    assert [briefing.briefing_id for briefing in registry.list_briefings()] == ['example', 'own']
    own = registry.get('own')
    assert own.enabled and own.recipients == ['reader@example.test'] and own.senders[0].name == 'Paper'
    assert own.labels['top'] == 'Die Wichtigsten' and own.labels['tech'] == 'Tech & AI'   # unnamed: default
    assert not registry.get('example').enabled
    (label, entries), = registry.override_entries().items()
    assert label.endswith('user/own.json') and [entry.path for entry in entries] == ['enabled', 'recipients']
    # The override line names a list by its length — a recipient's address never reaches the log.
    assert format_override_report(label, entries).endswith('enabled →true · recipients →1')


def test_an_invalid_or_duplicate_briefing_refuses_to_load(tmp_path):
    _write(tmp_path / 'bad', 'a.json', {'briefing_id': 'a', 'hour': 25})
    with pytest.raises(ConfigurationError, match='briefing a.json is invalid'):
        BriefingRegistry(tmp_path / 'bad').load()
    _write(tmp_path / 'limit', 'a.json', {'briefing_id': 'a', 'max_words': 400, 'refuse_over_words': 300})
    with pytest.raises(ConfigurationError, match='below max_words'):
        BriefingRegistry(tmp_path / 'limit').load()
    _write(tmp_path / 'dup', 'a.json', {'briefing_id': 'same'})
    _write(tmp_path / 'dup', 'b.json', {'briefing_id': 'same'})
    with pytest.raises(ConfigurationError, match="duplicate briefing_id 'same'"):
        BriefingRegistry(tmp_path / 'dup').load()
    with pytest.raises(ConfigurationError, match="no briefing 'nope'"):
        BriefingRegistry(tmp_path / 'missing').get('nope')


def test_the_tracked_templates_load_and_stay_off():
    from finiexragengine.configuration.app_config_manager import _BRIEFINGS_DIR
    registry = BriefingRegistry(_BRIEFINGS_DIR)
    registry.load()
    assert sorted((briefing.briefing_id, briefing.enabled, briefing.recipients)
                  for briefing in registry.list_briefings()) == [('example', False, []), ('example_weekly', False, [])]
