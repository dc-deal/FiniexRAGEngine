"""The example mascot set — drawn by program, MIT, in the repository — so a persona works for anyone who clones the
engine, and the public suite (CI included) runs the persona path against real files rather than skipping it.
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import get_args

from PIL import Image

from finiexragengine.core.digest.briefing_renderer import render_issue
from finiexragengine.core.digest.mascot import INTRO_MOMENTS, Mascot, cast_problems
from finiexragengine.types.config_types.briefing_types import BriefingConfig, BriefingPersonaConfig
from finiexragengine.types.digest_types import (
    BriefingItem,
    BriefingSelection,
    BriefingText,
    EditorialLine,
    FieldReport,
    MascotEmotion,
    MascotShown,
    WrittenItem,
)
from scripts.mascot.example_set import draw_set

_ROOT = Path(__file__).resolve().parents[2]
_SET = _ROOT / 'assets' / 'example_mascot'


def _snippet() -> dict:
    """The persona block the set's README shows — what a newcomer copies."""
    readme = (_SET / 'README.md').read_text(encoding='utf-8')
    block = readme.split('```json\n', 1)[1].split('```', 1)[0]
    return json.loads('{' + block + '}')['persona']


def test_the_example_set_is_what_its_script_draws_and_every_file_has_its_hash(tmp_path):
    drawn = draw_set(tmp_path)
    published = json.loads((_SET / 'index.json').read_text(encoding='utf-8'))
    assert [entry['id'] for entry in drawn['assets']] == [entry['id'] for entry in published['assets']]
    assert {key: value for key, value in drawn.items() if key != 'assets'} == \
        {key: value for key, value in published.items() if key != 'assets'}
    for entry in published['assets']:
        data = (_SET / entry['file']).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry['sha256'] and len(data) == entry['bytes'], entry['id']
        # The same pixels — PNG bytes may differ between Pillow versions, the drawing may not.
        with Image.open(_SET / entry['file']) as mine, Image.open(tmp_path / entry['file']) as again:
            assert mine.convert('RGBA').tobytes() == again.convert('RGBA').tobytes(), entry['id']
    # Small enough to live in the engine's history.
    assert sum(entry['bytes'] for entry in published['assets']) < 200 * 1024


def test_the_readme_snippet_assembles_and_every_choice_reaches_a_picture():
    persona = BriefingPersonaConfig(**_snippet())
    assert persona.enabled and persona.co.enabled and cast_problems(persona) == []
    assert BriefingConfig(briefing_id='x', prompt_version=12, persona=persona).persona.co.character == 'dash'
    dot, dash = Mascot(_SET), Mascot(_SET, 'dash')
    assert (dot.name, dash.name, dot.card, dash.card) == ('Dot', 'Dash', _SET / 'CARD_DOT.md', _SET / 'CARD_DASH.md')
    for emotion in get_args(MascotEmotion):
        assert dot.choose(emotion, INTRO_MOMENTS)['emotion'] == emotion          # each its own picture
        assert dash.on_location('Anywhere', emotion) is not None
    assert dot.sign_off()['id'] == 'emotes.wink' and dash.sign_off()['id'] == 'emotes.dash.wink'
    assert dot.scene('data-centre', 'joy') is not None and dot.scene('data-centre', 'serious') is None
    assert dash.on_location('Anywhere', 'serious')['id'] == 'emotes.dash.notebook'    # never cheerful on grave news


def test_an_issue_written_by_the_example_characters_carries_their_portraits():
    config = BriefingConfig(briefing_id='x', title='Example Briefing', prompt_version=12,
                            persona=BriefingPersonaConfig(**_snippet()))
    dot, dash = Mascot(_SET), Mascot(_SET, 'dash')
    selection = BriefingSelection(since=_now(), until=_now(), top=[BriefingItem(headline='h', facts='f.',
                                                                                 source_name='Example Daily')])
    text = BriefingText(intro='Good morning.', top=[WrittenItem(title='A rate decision', text='The bank held.',
                                                                by='co')],
                        more=[], tech=[], tech_more=[], week_ahead=[], today=[], outcomes=[], mood='calm',
                        field_report=FieldReport(section='top', index=0, place='Anywhere', mood='calm',
                                                 text='My view: patience.'),
                        handover='… and now over to Dash.', report_label='Dash · patched in from Anywhere',
                        editorial=[EditorialLine(speaker='lead', text='A quiet day.'),
                                   EditorialLine(speaker='co', text='Quiet is news too.')])
    shown = MascotShown(intro=dot.portrait(dot.choose('calm'), 76), outro=dot.portrait(dot.sign_off(), 40),
                        name='Dot', co_name='Dash', co_report=dash.portrait(dash.on_location('Anywhere', 'calm'), 76),
                        co_outro=dash.portrait(dash.sign_off(), 40), co_colour=dash.colour)
    issue = render_issue(selection, text, config, _now(), mascot=shown)
    assert [image.cid for image in issue.images] == ['mascot-emotes-calm-76@briefing', 'mascot-emotes-wink-40@briefing',
                                                     'mascot-emotes-dash-notebook-76@briefing',
                                                     'mascot-emotes-dash-wink-40@briefing']
    assert 'background:#e8743b' in issue.html and '<span style="font-weight:600">Dash</span> · Example Daily' in issue.html


def _now() -> datetime:
    return datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
