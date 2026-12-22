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

With a second correspondent (`BriefingCoConfig`) two more choices are made here, never by the model:

- her field report shows her `on-location` picture of the report's place (the index's `place`, case-insensitive,
  also when the answer's place names more around it: 'Washington, D.C.'); else, by the report's emotion and then
  its tone, one that names no place and no weather — a picture of another city, or of rain, would claim what no
  source says. A concerned report never shows a positive picture: without a concerned one it takes a neutral one;
- the persona's scene (a moment such as `data-centre`) shows its picture of that moment for the issue's emotion,
  else its tone — and none at all when the moment has neither, so a grave day never gets a cheerful scene.

The weekly edition shows both heads in their `weekend` pictures where the set has them (the same rule as a scene),
and above its closing segment a picture of the two together — category `pair`, an entry naming both `characters`:
the one the segment's topic names, else the set's general `off-the-record` one, else none.

A pair is shown as it was cut, a sticker on a transparent ground at a fixed width: two busts side by side do not fit
a disc. Each single picture is shown as a portrait (operator, 2026-12-19, after a newspaper's author byline): the figure on a
white disc, its head a fixed margin below the top and its bust cut by the circle, a wide figure narrowed so its
hands stay inside, and a faint ring so the disc reads on a white page as well. The disc is baked into the picture —
white on a dark issue too — because a mail client recolours a background in dark mode but never a picture's pixels,
and Outlook's Word engine ignores a rounded corner. It travels inside the mail at twice its shown diameter — sharp
on a high-density screen, a few kilobytes — and is drawn once per process and size.
"""
import io
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from finiexragengine.types.config_types.briefing_types import BriefingPersonaConfig, BriefingPersonalTopic
from finiexragengine.types.digest_types import InlineImage, MascotPicture

# What an emotion without a picture of its own falls back to, by its tone.
_TONE_FALLBACK: Dict[str, str] = {'positive': 'emotes.happy', 'neutral': 'emotes.content',
                                  'concerned': 'emotes.thinking'}
INTRO_MOMENTS: Tuple[str, ...] = ('morning', 'greeting', 'default')
SIGN_OFF = 'sign-off'
ON_LOCATION = 'on-location'
WEEKEND = 'weekend'                     # the weekly edition's heads
OFF_THE_RECORD = 'off-the-record'       # the pair picture for a weekly topic without one of its own
PAIR = 'pair'                           # the category of a picture of two characters together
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
        characters: Dict[str, Any] = index.get('characters') or {}
        self._cast: Dict[str, Any] = characters.get(self._character) or {}
        # The pictures of this character together with another, and every character's name for their alt text.
        self._pairs: List[Dict[str, Any]] = [asset for asset in index.get('assets', [])
                                             if asset.get('category') == PAIR
                                             and self._character in (asset.get('characters') or [])]
        self._names: Dict[str, str] = {key: (cast or {}).get('name') or key for key, cast in characters.items()}
        self._name: str = self._cast.get('name') or persona.get('name') or ''
        self._made: Dict[Tuple[str, int], MascotPicture] = {}

    @property
    def name(self) -> str:
        return self._name

    @property
    def known(self) -> bool:
        """Whether the index lists this character (a set from before characters were named lists none)."""
        return bool(self._cast)

    @property
    def card(self) -> Optional[Path]:
        """The character's card as the index names it, inside the set."""
        return self._directory / self._cast['card'] if self._cast.get('card') else None

    @property
    def colour(self) -> str:
        """The character's own colour: its palette's second entry — the first is the navy every character shares."""
        palette: List[str] = self._cast.get('palette') or []
        return palette[1] if len(palette) > 1 else (palette[0] if palette else '')

    def moments(self) -> List[str]:
        """Every moment this character's emotes are filed under."""
        return sorted({asset.get('moment') or '' for asset in self._emotes} - {''})

    def _tone(self, emotion: str) -> str:
        return next((tone for tone, emotions in self._tones.items() if emotion in emotions), 'neutral')

    def _by_feeling(self, pictures: Sequence[Dict[str, Any]], emotion: str) -> Optional[Dict[str, Any]]:
        """The first picture with the emotion, else with its tone; a concerned emotion without a concerned picture
        takes a neutral one, never a positive one."""
        tone = self._tone(emotion)
        for wanted in ([emotion], self._tones.get(tone, []), self._tones.get('neutral', []) if tone == 'concerned'
                       else []):
            found = next((asset for asset in pictures if asset.get('emotion') in wanted), None)
            if found is not None:
                return found
        return None

    def on_location(self, place: str, emotion: str) -> Optional[Dict[str, Any]]:
        """The picture for a field report from `place`: the place's own, else one that names no place and no
        weather, by the report's emotion and tone. None when the set has none that fits."""
        pictures = [asset for asset in self._emotes if asset.get('moment') == ON_LOCATION]
        tone = self._tone(emotion)
        wanted = ' '.join(place.casefold().split())
        for asset in pictures:
            named = ' '.join((asset.get('place') or '').casefold().split())
            if not named or not wanted:
                continue
            same = named == wanted or re.search(rf'(^|\W){re.escape(named.removeprefix("the "))}(\W|$)', wanted)
            if same and not (tone == 'concerned' and self._tone(asset.get('emotion') or '') == 'positive'):
                return asset
        return self._by_feeling([asset for asset in pictures
                                 if not asset.get('place') and not asset.get('weather')], emotion)

    def scene(self, moment: str, emotion: str) -> Optional[Dict[str, Any]]:
        """The picture of a scene for the issue's emotion, else its tone; None when the moment has neither."""
        pictures = [asset for asset in self._emotes if asset.get('moment') == moment]
        same = [asset for asset in pictures if asset.get('emotion') == emotion]
        if same:
            return same[0]
        tone = self._tone(emotion)
        return next((asset for asset in pictures if self._tone(asset.get('emotion') or '') == tone), None)

    def choose(self, emotion: str, moments: Sequence[str] = INTRO_MOMENTS) -> Optional[Dict[str, Any]]:
        """The index entry for an emotion: its emote with the most wanted moment, else the tone's fallback."""
        same = [asset for asset in self._emotes if asset.get('emotion') == emotion]
        if not same:
            same = [asset for asset in self._emotes if asset.get('id') == _TONE_FALLBACK.get(self._tone(emotion))]
        for moment in moments:
            for asset in same:
                if asset.get('moment') == moment:
                    return asset
        return same[0] if same else None

    def sign_off(self) -> Optional[Dict[str, Any]]:
        """The emote for the closing lines."""
        return next((asset for asset in self._emotes if asset.get('moment') == SIGN_OFF), None)

    def pair_ids(self) -> List[str]:
        """The ids of every picture that shows this character together with another."""
        return [asset['id'] for asset in self._pairs]

    def pair(self, picture_id: str = '') -> Optional[Dict[str, Any]]:
        """A picture of this character with another: the one `picture_id` names, else the general off-the-record
        one; None when the set has neither."""
        named = next((asset for asset in self._pairs if picture_id and asset['id'] == picture_id), None)
        return named or next((asset for asset in self._pairs if asset.get('moment') == OFF_THE_RECORD), None)

    def sticker(self, asset: Optional[Dict[str, Any]], width: int) -> Optional[MascotPicture]:
        """An index entry as it was cut, on its transparent ground, `width` pixels wide (its file at twice that);
        its alt text names the characters it shows."""
        if asset is None:
            return None
        key = (asset['id'], width)
        if key not in self._made:
            with Image.open(self._directory / asset['file']) as source:
                figure = source.convert('RGBA')
            height = round(width * figure.height / figure.width)
            figure = figure.resize((width * 2, height * 2), Image.LANCZOS)
            buffer = io.BytesIO()
            figure.save(buffer, format='PNG', optimize=True)
            cid = f'mascot-{asset["id"].replace(".", "-")}-{width}@briefing'
            names = [self._names.get(name, name) for name in asset.get('characters') or [self._character]]
            alt = ' and '.join(names)
            self._made[key] = MascotPicture(image=InlineImage(cid=cid, data=buffer.getvalue()), width=width,
                                            height=height, alt=alt, asset_id=asset['id'])
        return self._made[key]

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


def cast_problems(persona: BriefingPersonaConfig,
                  personal_topics: Sequence[BriefingPersonalTopic] = ()) -> List[str]:
    """What keeps a briefing's persona from being shown as configured: the set's index, the persona's card, and with
    a second correspondent her character in the index, her card, an `on-location` and a `sign-off` picture of hers,
    and a picture of the persona for every scene; for a weekly edition, the picture each personal topic names. Read
    at assembly and by the deploy script, before a restart."""
    if not persona.enabled:
        return []
    directory = Path(persona.assets)
    problems: List[str] = []
    if not Path(persona.card).is_file():
        problems.append(f'the persona card {persona.card} is missing')
    try:
        lead = Mascot(directory)
    except (OSError, ValueError) as exc:
        return problems + [f'the mascot set\'s index ({directory / "index.json"}) does not load: {exc}']
    pairs = lead.pair_ids()
    for entry in personal_topics:
        if entry.picture and entry.picture not in pairs:
            problems.append(f'weekly.personal_topics: the set has no picture \'{entry.picture}\' of '
                            f'{lead.name or "the persona"} with another (topic \'{entry.topic}\')')
    co = persona.co
    if not co.enabled:
        return problems
    for moment in persona.scenes:
        if moment not in lead.moments():
            problems.append(f'persona.scenes: the set has no picture of {lead.name or "the persona"} for '
                            f'\'{moment}\'')
    second = Mascot(directory, co.character)
    if not second.known:
        return problems + [f'persona.co.character \'{co.character}\' is not a character of the set\'s index']
    card = Path(co.card) if co.card else second.card
    if card is None or not card.is_file():
        problems.append(f'the card of \'{co.character}\' ({card or "none in the index"}) is missing')
    if ON_LOCATION not in second.moments():
        problems.append(f'the set has no {ON_LOCATION} picture of \'{co.character}\'')
    if second.sign_off() is None:
        problems.append(f'the set has no {SIGN_OFF} picture of \'{co.character}\'')
    return problems
