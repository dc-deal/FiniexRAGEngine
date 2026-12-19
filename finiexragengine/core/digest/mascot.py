"""The mascot's pictures, chosen by emotion — for an issue written as a persona (`BriefingPersonaConfig`).

The pictures live in one directory with an `index.json` (`assets/mascot/`, described in its `INDEX.md`): each emote
filed under one emotion from a closed list and the moment it suits (`morning`, `sign-off`, …). The writing call
names the issue's emotion; this picks the picture, so the model never names a file:

- the emotes with that emotion, the first whose moment is the most wanted one (`morning` before `greeting` before
  `default` for a morning issue's intro);
- an emotion with no picture falls back by its tone — `positive` to `emotes.happy`, `neutral` to `emotes.content`,
  `concerned` to `emotes.thinking`;
- the outro shows the `sign-off` picture, whatever the issue's emotion.

A picture travels inside the mail at twice its shown width — sharp on a high-density screen, a few kilobytes — and
is resized once per process.
"""
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from finiexragengine.types.digest_types import InlineImage, MascotPicture

# What an emotion without a picture of its own falls back to, by its tone.
_TONE_FALLBACK: Dict[str, str] = {'positive': 'emotes.happy', 'neutral': 'emotes.content',
                                  'concerned': 'emotes.thinking'}
INTRO_MOMENTS: Tuple[str, ...] = ('morning', 'greeting', 'default')
SIGN_OFF = 'sign-off'


class Mascot:
    """The mascot's emotes from its directory's index, as pictures for a mail."""

    def __init__(self, directory: Path) -> None:
        index: Dict[str, Any] = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
        self._directory = directory
        self._emotes: List[Dict[str, Any]] = [asset for asset in index.get('assets', [])
                                              if asset.get('category') == 'emote']
        self._tones: Dict[str, List[str]] = (index.get('vocabulary') or {}).get('tone') or {}
        self._name: str = (index.get('persona') or {}).get('name') or ''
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

    def picture(self, asset: Optional[Dict[str, Any]], width: int) -> Optional[MascotPicture]:
        """An index entry as an inline picture `width` pixels wide (its file at twice that); its alt text names the
        mascot and the emotion."""
        if asset is None:
            return None
        key = (asset['id'], width)
        if key not in self._made:
            with Image.open(self._directory / asset['file']) as source:
                image = source.convert('RGBA')
            height = max(1, round(width * image.height / image.width))
            image = image.resize((width * 2, height * 2), Image.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format='PNG', optimize=True)
            cid = 'mascot-' + asset['id'].replace('.', '-') + '@briefing'
            alt = ', '.join(part for part in (self._name, asset.get('emotion') or '') if part)
            self._made[key] = MascotPicture(image=InlineImage(cid=cid, data=buffer.getvalue()), width=width,
                                            height=height, alt=alt, asset_id=asset['id'])
        return self._made[key]
