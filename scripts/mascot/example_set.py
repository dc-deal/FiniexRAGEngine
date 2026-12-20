"""Draw the example mascot set — two neutral characters a briefing can be written by, in the set's own format.

The park's mascots live in a repository of their own, all rights reserved (`assets/mascot/`, not part of this one).
So that a persona works for anyone who clones the engine, this script draws a small example set by program —
flat figures from circles and rounded rectangles, no generated or copied picture — into `assets/example_mascot/`,
under the engine's MIT licence:

- **Dot**, the lead (blue): one picture per emotion of the closed list, a sign-off and a `data-centre` scene;
- **Dash**, the second correspondent (orange): two `on-location` pictures and a sign-off.

    python -m scripts.mascot.example_set                 # (re)draw assets/example_mascot/
    python -m scripts.mascot.example_set --out <dir>     # somewhere else, e.g. to compare

The drawing is deterministic: the same script draws the same pixels, and a test draws the set again and compares
it with the published one. `index.json` is written with every file's size and sha256, the way the engine counts a
set at boot. The cards and the README beside the pictures are written by hand, not by this script.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from PIL import Image, ImageDraw

Colour = Tuple[int, int, int, int]
_SCALE = 4                                  # drawn at four times the size, then reduced: smooth edges
_SIZE = (240, 260)                          # every picture, in pixels
_INK: Colour = (29, 42, 58, 255)            # #1d2a3a — outlines, eyes, mouths
_WHITE: Colour = (255, 255, 255, 255)
_FACE: Colour = (233, 241, 250, 255)        # the visor
_CHARACTERS: Dict[str, Dict[str, Any]] = {
    'dot': {'name': 'Dot', 'card': 'CARD_DOT.md', 'body': (47, 111, 214, 255), 'palette': ['#1d2a3a', '#2f6fd6']},
    'dash': {'name': 'Dash', 'card': 'CARD_DASH.md', 'body': (232, 116, 59, 255), 'palette': ['#1d2a3a', '#e8743b']},
}
_TONES: Dict[str, List[str]] = {'positive': ['joy', 'playful', 'confident', 'grateful', 'amused'],
                                'neutral': ['calm', 'pensive', 'determined'], 'concerned': ['unsure', 'serious']}
# (character, name, emotion, moment, face, prop): the face is drawn by `_face`, the prop by `_prop`.
_PICTURES: Sequence[Tuple[str, str, str, str, str, str]] = (
    ('dot', 'joy', 'joy', 'default', 'joy', ''),
    ('dot', 'playful', 'playful', 'default', 'playful', ''),
    ('dot', 'confident', 'confident', 'default', 'confident', ''),
    ('dot', 'grateful', 'grateful', 'default', 'grateful', ''),
    ('dot', 'amused', 'amused', 'default', 'amused', ''),
    ('dot', 'calm', 'calm', 'morning', 'calm', ''),
    ('dot', 'pensive', 'pensive', 'default', 'pensive', ''),
    ('dot', 'determined', 'determined', 'default', 'determined', ''),
    ('dot', 'unsure', 'unsure', 'default', 'unsure', ''),
    ('dot', 'serious', 'serious', 'default', 'serious', ''),
    ('dot', 'wink', 'playful', 'sign-off', 'wink', ''),
    ('dot', 'server-rack', 'confident', 'data-centre', 'confident', 'rack'),
    ('dash', 'microphone', 'confident', 'on-location', 'confident', 'microphone'),
    ('dash', 'notebook', 'calm', 'on-location', 'calm', 'notebook'),
    ('dash', 'wink', 'playful', 'sign-off', 'wink', ''),
)


def _box(x0: float, y0: float, x1: float, y1: float) -> Tuple[int, int, int, int]:
    """A box in the picture's own pixels, scaled to the drawing."""
    return (round(x0 * _SCALE), round(y0 * _SCALE), round(x1 * _SCALE), round(y1 * _SCALE))


def _line(draw: ImageDraw.ImageDraw, points: Sequence[Tuple[float, float]], width: float = 5) -> None:
    draw.line([(round(x * _SCALE), round(y * _SCALE)) for x, y in points], fill=_INK, width=round(width * _SCALE),
              joint='curve')


def _arc(draw: ImageDraw.ImageDraw, box: Tuple[float, float, float, float], start: int, end: int,
         width: float = 5) -> None:
    draw.arc(_box(*box), start, end, fill=_INK, width=round(width * _SCALE))


def _dot(draw: ImageDraw.ImageDraw, x: float, y: float, radius: float = 8) -> None:
    draw.ellipse(_box(x - radius, y - radius, x + radius, y + radius), fill=_INK)


def _face(draw: ImageDraw.ImageDraw, face: str) -> None:
    """Eyes, brows and mouth on the visor (x 66–174, y 66–146), one expression per emotion."""
    left, right, eyes, mouth = 96, 144, 100, 126
    if face in ('joy', 'amused', 'grateful'):
        # Eyes closed in a smile: arcs opening downwards; grateful's lower and softer.
        for x in (left, right):
            _arc(draw, (x - 11, eyes - 8, x + 11, eyes + 12), 200, 340)
    elif face in ('playful', 'wink'):
        _dot(draw, left, eyes)
        _line(draw, [(right - 11, eyes + 1), (right + 11, eyes + 1)])
    elif face == 'calm':
        for x in (left, right):
            _line(draw, [(x - 10, eyes + 2), (x + 10, eyes + 2)])
    elif face == 'pensive':
        for x in (left, right):
            _dot(draw, x + 5, eyes - 4, 7)
    else:
        for x in (left, right):
            _dot(draw, x, eyes)
    # Brows where the emotion needs them.
    if face == 'determined':
        _line(draw, [(left - 13, eyes - 20), (left + 9, eyes - 13)])
        _line(draw, [(right + 13, eyes - 20), (right - 9, eyes - 13)])
    elif face == 'serious':
        for x in (left, right):
            _line(draw, [(x - 12, eyes - 16), (x + 12, eyes - 16)])
    elif face == 'unsure':
        _line(draw, [(left - 12, eyes - 15), (left + 12, eyes - 15)])
        _arc(draw, (right - 13, eyes - 27, right + 13, eyes - 9), 200, 340)
    # The mouth.
    if face in ('joy', 'playful', 'wink'):
        _arc(draw, (100, mouth - 16, 140, mouth + 8), 20, 160)
    elif face == 'amused':
        draw.chord(_box(100, mouth - 12, 140, mouth + 14), 0, 180, fill=_INK)
    elif face == 'grateful':
        _arc(draw, (106, mouth - 10, 134, mouth + 4), 20, 160)
        for x in (left - 6, right + 6):                                         # a warm blush
            draw.ellipse(_box(x - 9, mouth - 12, x + 9, mouth - 4), fill=(244, 150, 160, 255))
    elif face == 'confident':
        _arc(draw, (104, mouth - 14, 144, mouth + 6), 20, 120)
    elif face == 'calm':
        _arc(draw, (106, mouth - 8, 134, mouth + 2), 30, 150)
    elif face == 'pensive':
        _line(draw, [(110, mouth), (130, mouth - 3)])
    elif face == 'unsure':
        _line(draw, [(104, mouth), (112, mouth - 4), (120, mouth), (128, mouth - 4), (136, mouth)], width=4)
    else:                                                       # determined, serious
        _line(draw, [(104, mouth), (136, mouth)])


def _prop(draw: ImageDraw.ImageDraw, prop: str, body: Colour) -> None:
    """What the hands hold, drawn over the shoulders."""
    if prop == 'rack':
        # A server rack beside the figure: three slots, each with a light.
        draw.rounded_rectangle(_box(176, 150, 232, 258), radius=4 * _SCALE, fill=(70, 82, 98, 255))
        for row in range(3):
            top = 160 + row * 32
            draw.rounded_rectangle(_box(182, top, 226, top + 24), radius=2 * _SCALE, fill=(40, 50, 64, 255))
            draw.ellipse(_box(215, top + 8, 223, top + 16), fill=(84, 214, 140, 255))
    elif prop == 'microphone':
        draw.rounded_rectangle(_box(150, 196, 160, 250), radius=3 * _SCALE, fill=(60, 60, 66, 255))
        draw.ellipse(_box(140, 172, 170, 202), fill=(90, 92, 100, 255))
        draw.ellipse(_box(138, 220, 172, 244), fill=body)                       # the hand
    elif prop == 'notebook':
        draw.rounded_rectangle(_box(82, 190, 158, 250), radius=4 * _SCALE, fill=_WHITE, outline=_INK,
                               width=3 * _SCALE)
        for row in range(3):
            _line(draw, [(94, 206 + row * 13), (146, 206 + row * 13)], width=2.5)


def draw_picture(character: str, face: str, prop: str) -> Image.Image:
    """One picture: a bust — shoulders, a rounded head with a light visor, two antennae — on a transparent ground."""
    body: Colour = _CHARACTERS[character]['body']
    shade: Colour = (body[0] * 3 // 4, body[1] * 3 // 4, body[2] * 3 // 4, 255)
    width, height = _SIZE
    canvas = Image.new('RGBA', (width * _SCALE, height * _SCALE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(_box(36, 182, 204, 300), radius=40 * _SCALE, fill=body)           # shoulders
    draw.rectangle(_box(104, 160, 136, 190), fill=shade)                                     # the neck
    for x in (84, 156):                                                                      # antennae
        draw.rectangle(_box(x - 2.5, 28, x + 2.5, 48), fill=shade)
        draw.ellipse(_box(x - 7, 20, x + 7, 34), fill=body)
    draw.rounded_rectangle(_box(50, 44, 190, 168), radius=34 * _SCALE, fill=body)            # head
    draw.rounded_rectangle(_box(66, 66, 174, 146), radius=24 * _SCALE, fill=_FACE)           # visor
    _face(draw, face)
    _prop(draw, prop, body)
    return canvas.resize(_SIZE, Image.LANCZOS)


def _png(picture: Image.Image) -> bytes:
    buffer = io.BytesIO()
    picture.save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()


def draw_set(out: Path) -> Dict[str, Any]:
    """Every picture into `out`, and the index beside them; returns the index."""
    assets: List[Dict[str, Any]] = []
    for character, name, emotion, moment, face, prop in _PICTURES:
        folder = 'emotes' if character == 'dot' else f'emotes/{character}'
        file = f'{folder}/{name}.png'
        data = _png(draw_picture(character, face, prop))
        (out / folder).mkdir(parents=True, exist_ok=True)
        (out / file).write_bytes(data)
        tone = next(tone for tone, emotions in _TONES.items() if emotion in emotions)
        assets.append({'id': f'emotes.{name}' if character == 'dot' else f'emotes.{character}.{name}', 'file': file,
                       'size': list(_SIZE), 'bytes': len(data), 'category': 'emote', 'character': character,
                       'emotion': emotion, 'tone': tone, 'moment': moment, 'reads_on': ['light', 'dark'],
                       'sha256': hashlib.sha256(data).hexdigest()})
    index = {'persona': {'id': 'dot', 'name': 'Dot', 'card': 'CARD_DOT.md'},
             'characters': {key: {'name': value['name'], 'card': value['card'], 'palette': value['palette']}
                            for key, value in _CHARACTERS.items()},
             'rights': {'notice': 'An example set, drawn by scripts/mascot/example_set.py — MIT, like the engine.'},
             'vocabulary': {'category': {'emote': 'bust, transparent, one emotion'},
                            'emotion': [emotion for emotions in _TONES.values() for emotion in emotions],
                            'tone': _TONES},
             'assets': assets}
    (out / 'index.json').write_text(json.dumps(index, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    return index


def main(argv: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description='Draw the example mascot set')
    parser.add_argument('--out', type=Path, default=Path('assets/example_mascot'),
                        help='where to draw it (default assets/example_mascot)')
    args = parser.parse_args(list(argv) or None)
    index = draw_set(args.out)
    total = sum(asset['bytes'] for asset in index['assets'])
    print(f'{len(index["assets"])} pictures · {total / 1024:.0f} KB · {args.out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
