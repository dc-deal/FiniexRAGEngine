"""The mascot's pictures by emotion — and the published set it reads (2026-12-19).

A tiny set is built by hand for the choice rules; the repository's own `assets/mascot/` is checked as the contract
the writing call relies on: every picture the index lists exists, and every emotion the answer may name has one.
"""
import io
import json
from pathlib import Path
from typing import get_args

from PIL import Image

from finiexragengine.core.digest.mascot import INTRO_MOMENTS, Mascot
from finiexragengine.types.digest_types import MascotEmotion

_ASSETS = Path(__file__).resolve().parents[2] / 'assets' / 'mascot'


def _set(directory: Path) -> Path:
    """Six emotes, 100 × 80 px, and the tones as the real index declares them."""
    emotes = [('happy', 'joy', 'default'), ('wave', 'joy', 'greeting'), ('coffee', 'calm', 'morning'),
              ('content', 'calm', 'default'), ('thinking', 'pensive', 'analysis'), ('wink', 'playful', 'sign-off')]
    (directory / 'emotes').mkdir(parents=True)
    assets = []
    for name, emotion, moment in emotes:
        Image.new('RGBA', (100, 80), (0, 0, 255, 255)).save(directory / 'emotes' / f'{name}.png')
        assets.append({'id': f'emotes.{name}', 'file': f'emotes/{name}.png', 'category': 'emote',
                       'emotion': emotion, 'moment': moment})
    index = {'persona': {'name': 'Pip'}, 'assets': assets,
             'vocabulary': {'tone': {'positive': ['joy', 'playful', 'confident'], 'neutral': ['calm', 'pensive'],
                                     'concerned': ['unsure', 'serious']}}}
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    return directory


def test_the_picture_follows_the_emotion_and_the_wanted_moment(tmp_path):
    mascot = Mascot(_set(tmp_path))
    assert mascot.choose('calm', INTRO_MOMENTS)['id'] == 'emotes.coffee'        # morning before default
    assert mascot.choose('joy', INTRO_MOMENTS)['id'] == 'emotes.wave'           # greeting before default
    assert mascot.choose('joy', ('insight',))['id'] == 'emotes.happy'           # no such moment: the first one
    assert mascot.sign_off()['id'] == 'emotes.wink'
    assert mascot.name == 'Pip'


def test_an_emotion_without_a_picture_falls_back_by_its_tone(tmp_path):
    mascot = Mascot(_set(tmp_path))
    assert mascot.choose('confident')['id'] == 'emotes.happy'                   # positive
    assert mascot.choose('determined')['id'] == 'emotes.content'                # not in any tone: neutral
    assert mascot.choose('serious')['id'] == 'emotes.thinking'                  # concerned
    (tmp_path / 'index.json').write_text(json.dumps({'assets': []}), encoding='utf-8')
    assert Mascot(tmp_path).choose('joy') is None                               # an empty set shows nothing


def test_a_picture_travels_at_twice_its_shown_width_with_its_aspect(tmp_path):
    mascot = Mascot(_set(tmp_path))
    picture = mascot.picture(mascot.choose('calm'), 56)
    assert (picture.width, picture.height) == (56, 45)                          # 100 × 80 scaled
    assert Image.open(io.BytesIO(picture.image.data)).size == (112, 90)
    assert picture.image.cid == 'mascot-emotes-coffee@briefing' and picture.alt == 'Pip, calm'
    assert mascot.picture(mascot.choose('calm'), 56) is picture                 # made once per process
    assert mascot.picture(None, 56) is None


def test_the_published_set_lists_only_files_it_has_and_shows_a_picture_for_every_emotion_an_answer_may_name():
    """The writing call's closed list and the index's vocabulary must not drift apart, and every emotion must reach
    a picture — its own, or its tone's fallback while its own is not drawn yet."""
    index = json.loads((_ASSETS / 'index.json').read_text(encoding='utf-8'))
    assert index['persona']['name'] == 'Pip'
    for asset in index['assets']:
        assert (_ASSETS / asset['file']).is_file(), asset['file']
    assert set(get_args(MascotEmotion)) == set(index['vocabulary']['emotion'])
    assert set(get_args(MascotEmotion)) == {e for emotions in index['vocabulary']['tone'].values() for e in emotions}
    mascot = Mascot(_ASSETS)
    for emotion in get_args(MascotEmotion):
        assert mascot.choose(emotion) is not None, emotion
    assert mascot.sign_off() is not None
    assert (_ASSETS / 'PERSONA.md').read_text(encoding='utf-8').startswith('# Pip')
