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

from finiexragengine.core.digest.mascot import INTRO_MOMENTS, Mascot, cast_problems
from finiexragengine.types.config_types.briefing_types import BriefingPersonaConfig, BriefingPersonalTopic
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


def _two_characters(directory: Path) -> Path:
    """A lead with a desk and a scene, and a second character with place, plain and weather pictures and a sign-off
    — the shapes the field report and the scene are chosen from."""
    pictures = [
        ('pip', 'desk', 'calm', 'default', {}), ('pip', 'wink', 'playful', 'sign-off', {}),
        ('pip', 'rack', 'confident', 'scene-a', {}), ('pip', 'cable', 'calm', 'scene-a', {}),
        ('ana', 'city', 'confident', 'on-location', {'place': 'Capital City'}),
        ('ana', 'harbour', 'pensive', 'on-location', {'place': 'the Harbour'}),
        ('ana', 'notes', 'calm', 'on-location', {}), ('ana', 'mic', 'confident', 'on-location', {}),
        ('ana', 'rain', 'determined', 'on-location', {'weather': 'rain'}),
        ('ana', 'wink', 'playful', 'sign-off', {})]
    (directory / 'emotes').mkdir(parents=True)
    assets = []
    for who, name, emotion, moment, extra in pictures:
        Image.new('RGBA', (100, 80), (0, 0, 255, 255)).save(directory / 'emotes' / f'{who}-{name}.png')
        assets.append({'id': f'emotes.{who}.{name}', 'file': f'emotes/{who}-{name}.png', 'category': 'emote',
                       'character': who, 'emotion': emotion, 'moment': moment, **extra})
    (directory / 'LEAD.md').write_text('# Lead', encoding='utf-8')
    (directory / 'ANA.md').write_text('# Ana', encoding='utf-8')
    index = {'persona': {'id': 'pip', 'name': 'Pip'}, 'assets': assets,
             'characters': {'pip': {'name': 'Pip', 'card': 'LEAD.md', 'palette': ['#000000', '#0000ff']},
                            'ana': {'name': 'Ana', 'card': 'ANA.md', 'palette': ['#000000', '#ff00aa']}},
             'vocabulary': {'tone': {'positive': ['joy', 'playful', 'confident'],
                                     'neutral': ['calm', 'pensive', 'determined'],
                                     'concerned': ['unsure', 'serious']}}}
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    return directory


def test_a_field_report_shows_the_place_else_a_plain_picture_by_feeling_and_never_another_place_or_weather(tmp_path):
    ana = Mascot(_two_characters(tmp_path), 'ana')
    assert ana.on_location('capital city', 'calm')['id'] == 'emotes.ana.city'          # case-insensitive
    assert ana.on_location('Capital City, North Quarter', 'calm')['id'] == 'emotes.ana.city'
    assert ana.on_location('Harbour', 'joy')['id'] == 'emotes.ana.harbour'             # 'the' is optional
    assert ana.on_location('Capital Citylands', 'calm')['id'] == 'emotes.ana.notes'    # whole words only
    # No picture of the place: by emotion, then tone, among those naming no place and no weather.
    assert ana.on_location('Elsewhere', 'confident')['id'] == 'emotes.ana.mic'
    assert ana.on_location('Elsewhere', 'joy')['id'] == 'emotes.ana.mic'               # positive
    assert ana.on_location('Elsewhere', 'determined')['id'] == 'emotes.ana.notes'      # never the rain
    assert ana.on_location('', 'pensive')['id'] == 'emotes.ana.notes'
    # A concerned report never shows a positive picture — not even its own place's.
    assert ana.on_location('Capital City', 'serious')['id'] == 'emotes.ana.notes'
    assert ana.on_location('the Harbour', 'serious')['id'] == 'emotes.ana.harbour'      # a neutral one may stay
    assert ana.sign_off()['id'] == 'emotes.ana.wink'
    assert ana.colour == '#ff00aa' and ana.card == tmp_path / 'ANA.md' and ana.known


def test_a_scene_follows_the_emotion_then_the_tone_and_is_never_shown_on_a_concerned_day(tmp_path):
    pip = Mascot(_two_characters(tmp_path))
    assert pip.scene('scene-a', 'calm')['id'] == 'emotes.pip.cable'
    assert pip.scene('scene-a', 'joy')['id'] == 'emotes.pip.rack'                      # positive
    assert pip.scene('scene-a', 'pensive')['id'] == 'emotes.pip.cable'                 # neutral
    assert pip.scene('scene-a', 'serious') is None and pip.scene('scene-a', 'unsure') is None
    assert pip.scene('scene-b', 'calm') is None
    assert pip.moments() == ['default', 'scene-a', 'sign-off']


def test_the_cast_check_names_what_keeps_a_second_correspondent_from_being_shown(tmp_path):
    directory = _two_characters(tmp_path)

    def persona(**co: object) -> BriefingPersonaConfig:
        return BriefingPersonaConfig(enabled=True, card=str(directory / 'LEAD.md'), assets=str(directory),
                                     scenes={'scene-a': 'a story about it'}, co={'enabled': True, **co})
    assert cast_problems(persona(character='ana')) == []
    assert cast_problems(BriefingPersonaConfig()) == []                                # no persona: nothing to check
    assert cast_problems(persona(character='bob')) == ["persona.co.character 'bob' is not a character of the set's "
                                                       'index']
    assert 'is missing' in cast_problems(persona(character='ana', card=str(directory / 'NONE.md')))[0]
    # The lead as the second correspondent: it has no on-location picture.
    assert cast_problems(persona(character='pip')) == ["the set has no on-location picture of 'pip'"]
    assert cast_problems(persona(character='ana').model_copy(update={'scenes': {'scene-b': 'x'}})) == [
        "persona.scenes: the set has no picture of Pip for 'scene-b'"]
    (directory / 'emotes' / 'ana-wink.png').unlink()
    index = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
    index['assets'] = [asset for asset in index['assets'] if asset['id'] != 'emotes.ana.wink']
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    assert cast_problems(persona(character='ana')) == ["the set has no sign-off picture of 'ana'"]



def test_a_picture_of_two_is_the_one_a_topic_names_else_the_general_one_as_a_sticker_never_a_byline(tmp_path):
    """The weekly edition's picture of both (2026-12-22): category `pair`, naming both characters; shown as cut — a
    wide sticker on a transparent ground at twice its width — and never chosen for one character's byline."""
    directory = _two_characters(tmp_path)
    index = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
    (directory / 'pairs').mkdir()
    for name, moment in (('chess', ''), ('whisper', 'off-the-record')):
        Image.new('RGBA', (300, 200), (0, 0, 255, 255)).save(directory / 'pairs' / f'{name}.png')
        entry = {'id': f'pair.{name}', 'file': f'pairs/{name}.png', 'category': 'pair', 'characters': ['pip', 'ana'],
                 'emotion': 'joy'}
        index['assets'].append({**entry, 'moment': moment} if moment else {**entry, 'topic': 'Chess'})
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    pip, ana = Mascot(directory), Mascot(directory, 'ana')
    assert pip.pair('pair.chess')['id'] == 'pair.chess'
    assert pip.pair('')['id'] == pip.pair('pair.gone')['id'] == 'pair.whisper'
    assert ana.pair_ids() == ['pair.chess', 'pair.whisper']
    assert pip.choose('joy') is None            # both pairs are joyful, and he has no joyful picture of his own
    sticker = pip.sticker(pip.pair('pair.chess'), 150)
    assert (sticker.width, sticker.height, sticker.alt) == (150, 100, 'Pip and Ana')
    assert sticker.image.cid == 'mascot-pair-chess-150@briefing'
    with Image.open(io.BytesIO(sticker.image.data)) as image:
        assert image.size == (300, 200) and image.mode == 'RGBA'
    assert pip.sticker(None, 150) is None
    persona = BriefingPersonaConfig(enabled=True, card=str(directory / 'LEAD.md'), assets=str(directory), scenes={},
                                    co={'enabled': True, 'character': 'ana'})
    topics = [BriefingPersonalTopic(topic='Chess', picture='pair.chess'), BriefingPersonalTopic(topic='Tea'),
              BriefingPersonalTopic(topic='Kites', picture='pair.kites')]
    assert cast_problems(persona, topics) == [
        "weekly.personal_topics: the set has no picture 'pair.kites' of Pip with another (topic 'Kites')"]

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
        # Every picture of a figure names whose it is — a picture of two names both; only lettering stands for no one.
        names = asset.get('characters') if asset['category'] == 'pair' else [asset.get('character')]
        assert asset['category'] == 'brand' or (names and all(name in index['characters'] for name in names)), \
            asset['id']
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
    # The second correspondent of the park's set: a sign-off, a picture of a place, and no weather or other city
    # as a fallback; the persona's data-centre scene is never shown on a concerned day.
    pipette = Mascot(_ASSETS, 'pipette')
    assert pipette.sign_off()['id'] == 'emotes.pipette.wink'
    assert pipette.on_location('New York', 'calm')['id'] == 'emotes.pipette.new-york'
    for emotion in get_args(MascotEmotion):
        fallback = pipette.on_location('Nowhere in particular', emotion)
        assert fallback is not None and not fallback.get('place') and not fallback.get('weather'), emotion
    assert mascot.scene('data-centre', 'serious') is None and mascot.scene('data-centre', 'calm') is not None
    assert cast_problems(BriefingPersonaConfig(enabled=True, card=str(_ASSETS / 'PERSONA.md'), assets=str(_ASSETS),
                                               co={'enabled': True, 'character': 'pipette'})) == []
    # The weekly edition's pictures of the two: the general one for a topic without its own, and the Saturday heads
    # never taken for a byline on a weekday (they are a moment of their own).
    assert mascot.pair()['id'] == 'pair.off-the-record' and mascot.pair('pair.fitness')['id'] == 'pair.fitness'
    assert pipette.pair_ids() == mascot.pair_ids() and len(mascot.pair_ids()) >= 15


@_PUBLISHED
def test_every_picture_the_published_set_lists_is_there_as_it_was_cut():
    """The set arrives by its own pull: a file missing or from another cut fails here, as it is counted at boot."""
    index = json.loads((_ASSETS / 'index.json').read_text(encoding='utf-8'))
    missing = [asset['file'] for asset in index['assets'] if not (_ASSETS / asset['file']).is_file()]
    changed = [asset['file'] for asset in index['assets'] if asset['file'] not in missing
               and hashlib.sha256((_ASSETS / asset['file']).read_bytes()).hexdigest() != asset.get('sha256')]
    assert (missing, changed) == ([], []), f'{len(missing)} missing, {len(changed)} changed of {len(index["assets"])}'
    assert (_ASSETS / 'PERSONA.md').read_text(encoding='utf-8').startswith('# Pip')
