"""The mascot's pictures, chosen by emotion — for an issue written as a persona (`BriefingPersonaConfig`).

The pictures live in one directory with an `index.json` (`assets/mascot/`, the set's own repository cloned into the
tree, described in its `INDEX.md`): each emote
filed under one emotion from a closed list and the moment it suits (`morning`, `sign-off`, …), and under the
character it shows — the set holds more than one, and a persona's byline shows only its own. The writing call
names the issue's emotion; this picks the picture, so the model never names a file:

- the emotes with that emotion, the first whose moment is the most wanted one (`morning` before `greeting` before
  `default` for a morning issue's intro);
- an emotion with no picture falls back by its tone — `positive` to `emotes.happy`, `neutral` to `emotes.content`,
  `concerned` to `emotes.thinking`;
- the outro shows the `sign-off` picture, whatever the issue's emotion.

Each picture is shown as a portrait (operator, 2026-12-19, after a newspaper's author byline): the figure on a
white disc, its head a fixed margin below the top and its bust cut by the circle, a wide figure narrowed so its
hands stay inside, and a faint ring so the disc reads on a white page as well. The disc is baked into the picture —
white on a dark issue too — because a mail client recolours a background in dark mode but never a picture's pixels,
and Outlook's Word engine ignores a rounded corner. It travels inside the mail at twice its shown diameter — sharp
on a high-density screen, a few kilobytes — and is drawn once per process and size.
"""
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from finiexragengine.types.digest_types import InlineImage, MascotPicture

# What an emotion without a picture of its own falls back to, by its tone.
_TONE_FALLBACK: Dict[str, str] = {'positive': 'emotes.happy', 'neutral': 'emotes.content',
                                  'concerned': 'emotes.thinking'}
INTRO_MOMENTS: Tuple[str, ...] = ('morning', 'greeting', 'default')
SIGN_OFF = 'sign-off'
# The portrait, in shares of its diameter: the room above the head, how far the figure reaches (past the bottom edge,
# so the circle cuts the bust), and the widest it may be.
_HEAD_ROOM = 0.15
_REACH = 1.04
_MAX_WIDTH = 0.94
_RING = (214, 214, 214, 255)            # #d6d6d6: shows on a white page, quiet on a dark one
_DRAW_SCALE = 4                         # drawn at four times the file's size, then reduced: a smooth circle


class Mascot:
    """The mascot's emotes from its directory's index, as pictures for a mail."""

    def __init__(self, directory: Path, character: Optional[str] = None) -> None:
        index: Dict[str, Any] = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
        persona: Dict[str, Any] = index.get('persona') or {}
        self._directory = directory
        # The character whose emotes these are: the one asked for, else the set's persona. An entry that names no
        # character is the persona's, so a set from before characters were named stays as it was.
        self._character: str = character or persona.get('id') or ''
        self._emotes: List[Dict[str, Any]] = [asset for asset in index.get('assets', [])
                                              if asset.get('category') == 'emote'
                                              and asset.get('character', self._character) == self._character]
        self._tones: Dict[str, List[str]] = (index.get('vocabulary') or {}).get('tone') or {}
        cast: Dict[str, Any] = (index.get('characters') or {}).get(self._character) or {}
        self._name: str = cast.get('name') or persona.get('name') or ''
        self._made: Dict[Tuple[str, int], MascotPicture] = {}

    @property
    def name(self) -> str:
        return self._name

    def choose(self, emotion: str, moments: Sequence[str] = INTRO_MOMENTS) -> Optional[Dict[str, Any]]:
        """The index entry for an emotion: its emote with the most wanted moment, else the tone's fallback."""
        same = [asset for asset in self._emotes if asset.get('emotion') == emotion]
        if not same:
            tone = next((tone for tone, emotions in self._tones.items() if emotion in emotions), 'neutral')
            same = [asset for asset in self._emotes if asset.get('id') == _TONE_FALLBACK.get(tone)]
        for moment in moments:
            for asset in same:
                if asset.get('moment') == moment:
                    return asset
        return same[0] if same else None

    def sign_off(self) -> Optional[Dict[str, Any]]:
        """The emote for the closing lines."""
        return next((asset for asset in self._emotes if asset.get('moment') == SIGN_OFF), None)

    def portrait(self, asset: Optional[Dict[str, Any]], diameter: int) -> Optional[MascotPicture]:
        """An index entry as a round inline portrait `diameter` pixels across (its file at twice that); its alt text
        names the mascot and the emotion."""
        if asset is None:
            return None
        key = (asset['id'], diameter)
        if key not in self._made:
            with Image.open(self._directory / asset['file']) as source:
                figure = source.convert('RGBA')
            size = diameter * 2 * _DRAW_SCALE
            # Fitted by height, so every head sits the same margin below the top; a wide figure by its width.
            height = size * (_REACH - _HEAD_ROOM)
            width = height * figure.width / figure.height
            if width > size * _MAX_WIDTH:
                width = size * _MAX_WIDTH
                height = width * figure.height / figure.width
            figure = figure.resize((round(width), round(height)), Image.LANCZOS)
            ground = Image.new('RGBA', (size, size), (255, 255, 255, 255))
            ground.alpha_composite(figure, ((size - figure.width) // 2, round(size * _HEAD_ROOM)))
            mask = Image.new('L', (size, size), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
            disc = Image.new('RGBA', (size, size), (0, 0, 0, 0))     # transparent outside the circle
            disc.paste(ground, (0, 0), mask)
            # The ring: three quarters of a shown pixel, whatever the diameter.
            ImageDraw.Draw(disc).ellipse((0, 0, size - 1, size - 1), outline=_RING, width=3 * _DRAW_SCALE // 2)
            disc = disc.resize((diameter * 2, diameter * 2), Image.LANCZOS)
            buffer = io.BytesIO()
            disc.save(buffer, format='PNG', optimize=True)
            # The size is part of the id: the byline and the signature may show the same emote at two sizes.
            cid = f'mascot-{asset["id"].replace(".", "-")}-{diameter}@briefing'
            alt = ', '.join(part for part in (self._name, asset.get('emotion') or '') if part)
            self._made[key] = MascotPicture(image=InlineImage(cid=cid, data=buffer.getvalue()), width=diameter,
                                            height=diameter, alt=alt, asset_id=asset['id'])
        return self._made[key]
