"""The briefing's image cache — each subject resolved once, each tile baked once, all kept on the machine
(`image_cache_dir`).

`index.json` maps a subject (`kind:name`, as the writing call named it) to what the resolver found: the Wikidata
item, the Commons file, its licence and author, the thumbnail and the subject's own tile on disk — or to "no free
image". A file is fetched again after `FILE_DAYS`, "no free image" is asked again after `NONE_DAYS`: logos change
rarely, and a company may gain a free logo. A recurring company or coin costs no request after its first issue.

**What the issue shows is a baked tile**, never the thumbnail itself: a white rounded card at twice its display
size, the corners transparent, one optimised PNG of a few KB. A mail client in dark mode recolours backgrounds but
never an image's pixels, so a dark wordmark keeps its white ground in every client and theme — a white table cell
around a transparent logo was turned dark by a client's own dark mode in the prototype.

- **One subject** — a single tile, `TILE` (96 × 52): a logo or a flag fitted into the card; a person as a round crop
  from the top of the portrait, never the upright photo itself, which shrinks to a sliver in a landscape card.
- **Two subjects** — a split tile, `SPLIT_TILE` (120 × 64, larger, so both stay legible): a thin diagonal through the
  middle, the higher-ranked subject top left, the second bottom right. Baked from the two thumbnails on first use and
  kept under a name drawn from both, so the same pair is baked once.
"""
import hashlib
import io
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from finiexragengine.types.digest_types import CommonsFile, StoryImage, StoryTile

logger = logging.getLogger(__name__)

TILE = (96, 52)                           # a single tile as the issue shows it, CSS pixels
SPLIT_TILE = (120, 64)                    # a split tile: two subjects, so a little larger
_SCALE = 2                                # baked at twice the display size, for sharp screens
_PAD = 6                                  # the margin inside the card, CSS pixels
_RADIUS = 14                              # the card's corner radius, baked pixels
_OUTLINE = (217, 217, 217, 255)           # a faint outline, so a white card shows on a white page too
_DIAGONAL = (200, 200, 200, 255)          # the split tile's slash
FILE_DAYS = 90
NONE_DAYS = 30
# The rule an answer was found under; an answer found under an older rule is asked again. 2 (2026-12-05): a product
# needs a maker in Wikidata. 3 (2026-12-12): a company and a symbol need their category, and the Wikipedia title wins
# over a namesake — a town's flag once stood for a coin. A person's rule did not change, so a portrait is kept.
_RULE = 3


def _card(width: int, height: int) -> Image.Image:
    card = Image.new('RGBA', (width * _SCALE, height * _SCALE), (0, 0, 0, 0))
    ImageDraw.Draw(card).rounded_rectangle((0, 0, width * _SCALE - 1, height * _SCALE - 1), radius=_RADIUS,
                                           fill=(255, 255, 255, 255), outline=_OUTLINE, width=_SCALE)
    return card


def _open(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as source:
        return source.convert('RGBA')


def _fitted(picture: Image.Image, width: int, height: int) -> Image.Image:
    scale = min(width / picture.width, height / picture.height)
    return picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))),
                          Image.LANCZOS)


def _round(picture: Image.Image, diameter: int) -> Image.Image:
    """A person: a square from the top of the portrait — where the face is — cut as a circle."""
    side = min(picture.width, picture.height)
    left = (picture.width - side) // 2
    square = picture.crop((left, 0, left + side, side)).resize((diameter, diameter), Image.LANCZOS)
    mask = Image.new('L', (diameter, diameter), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, diameter - 1, diameter - 1), fill=255)
    out = Image.new('RGBA', (diameter, diameter), (0, 0, 0, 0))
    out.paste(square, (0, 0), mask)
    return out


def _shaped(data: bytes, kind: str, width: int, height: int) -> Image.Image:
    """One subject's picture for a box of that size: a person round, anything else fitted."""
    picture = _open(data)
    return _round(picture, min(width, height)) if kind == 'person' else _fitted(picture, width, height)


def _png(card: Image.Image) -> bytes:
    out = io.BytesIO()
    card.save(out, format='PNG', optimize=True)
    return out.getvalue()


def bake_tile(data: bytes, kind: str = 'company') -> bytes:
    """A single tile: the subject centred on the card. Raises when the bytes are no image Pillow can read — the
    caller treats that as no image."""
    width, height = TILE
    card = _card(width, height)
    picture = _shaped(data, kind, (width - 2 * _PAD) * _SCALE, (height - 2 * _PAD) * _SCALE)
    card.alpha_composite(picture, ((card.width - picture.width) // 2, (card.height - picture.height) // 2))
    return _png(card)


def bake_split(first: Tuple[bytes, str], second: Tuple[bytes, str]) -> bytes:
    """A split tile: a diagonal through the middle, the first subject top left, the second bottom right."""
    width, height = SPLIT_TILE
    card = _card(width, height)
    full_width, full_height, pad = card.width, card.height, _PAD * _SCALE
    ImageDraw.Draw(card).line((round(full_width * 0.60), pad, round(full_width * 0.40), full_height - pad),
                              fill=_DIAGONAL, width=_SCALE)
    box_width, box_height = round(full_width * 0.50) - pad, round(full_height * 0.62) - pad
    top_left = _shaped(first[0], first[1], box_width, box_height)
    bottom_right = _shaped(second[0], second[1], box_width, box_height)
    card.alpha_composite(top_left, (pad, pad))
    card.alpha_composite(bottom_right, (full_width - pad - bottom_right.width, full_height - pad - bottom_right.height))
    return _png(card)


def subject_key(kind: str, name: str) -> str:
    return f'{kind}:{" ".join(name.split()).casefold()}'


def _extension(data: bytes) -> str:
    return 'png' if data[:8] == b'\x89PNG\r\n\x1a\n' else 'jpg' if data[:3] == b'\xff\xd8\xff' else 'img'


class ImageCache:
    """Subjects, thumbnails and tiles on disk. Not shared between processes: only the worker process runs a
    briefing."""

    def __init__(self, folder: Path, today: Callable[[], date] = lambda: datetime.now(timezone.utc).date()) -> None:
        self._folder = folder
        self._today = today
        self._index_path = folder / 'index.json'
        self._index: Dict[str, Dict[str, Any]] = {}
        if self._index_path.exists():
            try:
                self._index = json.loads(self._index_path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                # A damaged index costs lookups, never an issue: start empty and rebuild it.
                logger.warning('[BRIEFING] image cache index unreadable, starting empty: %s', type(exc).__name__)

    def get(self, kind: str, name: str) -> Tuple[bool, Optional[StoryImage]]:
        """(fresh, image): `fresh` when the subject was resolved recently enough to trust the answer — the image,
        or None for "no free image". A stale or unknown subject, or one whose files are gone, is (False, None)."""
        entry = self._index.get(subject_key(kind, name))
        if entry is None:
            return False, None
        if kind != 'person' and entry.get('rule', 1) < _RULE:
            return False, None
        age = self._today() - date.fromisoformat(entry['checked'])
        if 'item' not in entry:
            return age < timedelta(days=NONE_DAYS), None
        files_there = all(entry.get(key) and (self._folder / entry[key]).exists() for key in ('raw', 'tile'))
        if age >= timedelta(days=FILE_DAYS) or not files_there:
            return False, None
        return True, self._image(kind, name, entry)

    def put(self, kind: str, name: str, found: Optional[CommonsFile]) -> Optional[StoryImage]:
        """Record what the resolver found — a file, kept as its thumbnail and baked into the subject's tile here, or
        None for "no free image" — and return the image. Bytes that are no readable image count as no image."""
        entry: Dict[str, Any] = {'checked': self._today().isoformat(), 'rule': _RULE}
        if found is not None:
            try:
                tile = bake_tile(found.data, kind)
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                logger.warning('[BRIEFING] image %s unreadable (%s): no image', found.commons, type(exc).__name__)
                tile = None
            if tile is not None:
                self._folder.mkdir(parents=True, exist_ok=True)
                stem = f'{found.item}_{hashlib.sha1(found.commons.encode("utf-8")).hexdigest()[:8]}'
                raw = f'raw_{stem}.{_extension(found.data)}'
                tile_name = f'tile_{stem}{"_round" if kind == "person" else ""}.png'
                (self._folder / raw).write_bytes(found.data)
                (self._folder / tile_name).write_bytes(tile)
                entry.update(item=found.item, commons=found.commons, licence=found.licence, artist=found.artist,
                             raw=raw, tile=tile_name)
        self._index[subject_key(kind, name)] = entry
        return self._image(kind, name, entry) if 'item' in entry else None

    def tile_for(self, images: Sequence[StoryImage]) -> StoryTile:
        """The tile a story shows: its one subject's own tile, or the split tile of its first two, baked from their
        thumbnails on first use."""
        if len(images) == 1:
            return StoryTile(path=images[0].tile, width=TILE[0], height=TILE[1], alt=images[0].subject,
                             images=(images[0],))
        first, second = images[0], images[1]
        name = hashlib.sha1(f'{first.raw.name}|{first.kind}|{second.raw.name}|{second.kind}'.encode('utf-8'))
        path = self._folder / f'split_{name.hexdigest()[:12]}.png'
        if not path.exists():
            path.write_bytes(bake_split((first.raw.read_bytes(), first.kind), (second.raw.read_bytes(), second.kind)))
        return StoryTile(path=path, width=SPLIT_TILE[0], height=SPLIT_TILE[1],
                         alt=f'{first.subject} / {second.subject}', images=(first, second))

    def save(self) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        temporary = self._index_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self._index, indent=1, ensure_ascii=False, sort_keys=True), encoding='utf-8')
        temporary.replace(self._index_path)

    def _image(self, kind: str, name: str, entry: Dict[str, Any]) -> StoryImage:
        return StoryImage(kind=kind, subject=name, item=entry['item'], commons=entry['commons'],
                          licence=entry.get('licence', ''), artist=entry.get('artist', ''),
                          tile=self._folder / entry['tile'], raw=self._folder / entry['raw'])
