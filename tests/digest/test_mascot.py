"""The mascot's pictures by emotion, drawn as round portraits — and the published set it reads (2026-12-19).

A tiny set is built by hand for the choice rules; the published set — its own repository, cloned into `assets/mascot/`
— is checked as the contract the writing call relies on: every picture the index lists exists, and every emotion the
answer may name has one.
"""
import hashlib
import io
import json
from pathlib import Path
from typing import get_args

import pytest
from PIL import Image

from finiexragengine.core.digest.mascot import INTRO_MOMENTS, Mascot
from finiexragengine.types.digest_types import MascotEmotion

_ASSETS = Path(__file__).resolve().parents[2] / 'assets' / 'mascot'
# The published set is its own repository, cloned into `assets/mascot/` (2026-12-20): where it is not cloned, the tests
# that read it are skipped, and where it is, every file it lists must be there.
_PUBLISHED = pytest.mark.skipif(not (_ASSETS / 'index.json').is_file(),
                                reason='the mascot set is not cloned into assets/mascot')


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


def test_a_portrait_is_a_white_disc_with_a_faint_ring_and_transparent_corners_at_twice_its_diameter(tmp_path):
    """The disc is baked into the picture: a mail client recolours a background in dark mode, never a picture."""
    mascot = Mascot(_set(tmp_path))
    portrait = mascot.portrait(mascot.choose('calm'), 76)
    assert (portrait.width, portrait.height) == (76, 76)
    image = Image.open(io.BytesIO(portrait.image.data)).convert('RGBA')
    assert image.size == (152, 152)
    assert image.getpixel((0, 0))[3] == 0 and image.getpixel((151, 151))[3] == 0     # transparent outside
    assert image.getpixel((76, 12)) == (255, 255, 255, 255)                          # white room above the head
    assert image.getpixel((76, 100))[:3] == (0, 0, 255)                              # the figure
    # A wide figure is narrowed so its hands stay inside, and ends above the bottom edge.
    assert image.getpixel((2, 76))[:3] != (0, 0, 255) and image.getpixel((8, 76))[:3] == (0, 0, 255)
    assert image.getpixel((76, 145)) == (255, 255, 255, 255)
    for top_or_bottom in (0, 151):                                                   # the ring, all the way round
        red, green, blue, alpha = image.getpixel((76, top_or_bottom))
        assert alpha == 255 and 150 < red < 250 and red == green == blue
    # A tall figure is fitted by its height: the circle cuts its bust.
    Image.new('RGBA', (60, 100), (0, 0, 255, 255)).save(tmp_path / 'emotes' / 'tall.png')
    tall = Image.open(io.BytesIO(mascot.portrait({'id': 'emotes.tall', 'file': 'emotes/tall.png'}, 76).image.data))
    assert tall.convert('RGBA').getpixel((76, 145))[:3] == (0, 0, 255)
    assert portrait.image.cid == 'mascot-emotes-coffee-76@briefing' and portrait.alt == 'Pip, calm'
    assert mascot.portrait(mascot.choose('calm'), 76) is portrait                    # drawn once per process
    # The same emote at another size is another picture with its own id: the byline and the signature may meet.
    small = mascot.portrait(mascot.choose('calm'), 40)
    assert small.image.cid == 'mascot-emotes-coffee-40@briefing' and Image.open(io.BytesIO(small.image.data)).size == (80, 80)
    assert mascot.portrait(None, 76) is None


def test_a_persona_shows_only_its_own_character_and_never_an_emoji(tmp_path):
    """Two characters in one set (2026-12-20): one's byline never shows the other's picture, not even for an
    emotion only the other has one for; an entry that names no character is the persona's; an emoji is never
    chosen."""
    (tmp_path / 'pictures').mkdir()
    assets = []
    for picture_id, character, emotion, moment, category in (
            ('emotes.happy', None, 'joy', 'default', 'emote'),                 # from before characters were named
            ('emotes.thinking', 'pip', 'pensive', 'analysis', 'emote'),
            ('emotes.pipette.reporting', 'pipette', 'confident', 'on-location', 'emote'),
            ('emotes.pipette.wink', 'pipette', 'playful', 'sign-off', 'emote'),
            ('emoji.face-with-tears-of-joy', 'pip', 'amused', 'default', 'emoji')):
        Image.new('RGBA', (100, 80), (0, 0, 255, 255)).save(tmp_path / 'pictures' / f'{picture_id}.png')
        entry = {'id': picture_id, 'file': f'pictures/{picture_id}.png', 'category': category, 'emotion': emotion,
                 'moment': moment}
        if character:
            entry['character'] = character
        assets.append(entry)
    index = {'persona': {'id': 'pip', 'name': 'Pip'},
             'characters': {'pip': {'name': 'Pip'}, 'pipette': {'name': 'Pipette'}}, 'assets': assets,
             'vocabulary': {'tone': {'positive': ['joy', 'playful', 'confident', 'amused'], 'neutral': ['pensive'],
                                     'concerned': ['serious']}}}
    (tmp_path / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    pip = Mascot(tmp_path)
    assert pip.name == 'Pip'
    assert pip.choose('confident')['id'] == 'emotes.happy'       # hers is not his: his own tone's fallback
    assert pip.choose('amused')['id'] == 'emotes.happy'          # the emoji is never chosen
    assert pip.sign_off() is None                                 # only she has a sign-off picture
    pipette = Mascot(tmp_path, character='pipette')
    assert pipette.name == 'Pipette'
    assert pipette.choose('confident')['id'] == 'emotes.pipette.reporting'
    assert pipette.sign_off()['id'] == 'emotes.pipette.wink'


@_PUBLISHED
def test_the_published_set_lists_only_files_it_has_and_shows_a_picture_for_every_emotion_an_answer_may_name():
    """The writing call's closed list and the index's vocabulary must not drift apart, and every emotion must reach
    a picture — its own, or its tone's fallback while its own is not drawn yet."""
    index = json.loads((_ASSETS / 'index.json').read_text(encoding='utf-8'))
    assert index['persona']['name'] == 'Pip' and index['persona']['id'] in index['characters']
    ids = [asset['id'] for asset in index['assets']]
    assert len(ids) == len(set(ids))
    for asset in index['assets']:
        assert (_ASSETS / asset['file']).is_file(), asset['file']
        assert asset['category'] in index['vocabulary']['category'], asset['id']
        # Every picture of a figure names whose it is; only lettering stands for no one.
        assert asset['category'] == 'brand' or asset.get('character') in index['characters'], asset['id']
        # An emoji carries the character itself and its CLDR name; it is never chosen by emotion.
        assert asset['category'] != 'emoji' or (asset.get('emoji') and asset.get('name')), asset['id']
    for character in index['characters'].values():
        assert (_ASSETS / character['card']).is_file(), character['card']
    assert set(get_args(MascotEmotion)) == set(index['vocabulary']['emotion'])
    assert set(get_args(MascotEmotion)) == {e for emotions in index['vocabulary']['tone'].values() for e in emotions}
    mascot = Mascot(_ASSETS)
    for emotion in get_args(MascotEmotion):
        assert mascot.choose(emotion) is not None, emotion
        assert mascot.choose(emotion)['character'] == 'pip', emotion
    assert mascot.sign_off() is not None
    assert mascot.choose('serious')['id'] == 'emotes.serious'          # its own picture since round 2


@_PUBLISHED
def test_every_picture_the_published_set_lists_is_there_as_it_was_cut():
    """The set arrives by its own pull: a file missing or from another cut fails here, as it is counted at boot."""
    index = json.loads((_ASSETS / 'index.json').read_text(encoding='utf-8'))
    missing = [asset['file'] for asset in index['assets'] if not (_ASSETS / asset['file']).is_file()]
    changed = [asset['file'] for asset in index['assets'] if asset['file'] not in missing
               and hashlib.sha256((_ASSETS / asset['file']).read_bytes()).hexdigest() != asset.get('sha256')]
    assert (missing, changed) == ([], []), f'{len(missing)} missing, {len(changed)} changed of {len(index["assets"])}'
    assert (_ASSETS / 'PERSONA.md').read_text(encoding='utf-8').startswith('# Pip')
