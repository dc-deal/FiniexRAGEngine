"""The briefing's image cache — each subject resolved once, each image baked into its tile once, both kept on the
machine (`image_cache_dir`).

`index.json` maps a subject (`kind:name`, as the writing call named it) to what the resolver found: the Wikidata
item, the Commons file, its licence and author, and the tile on disk — or to "no free image". A file is fetched
again after `FILE_DAYS`, "no free image" is asked again after `NONE_DAYS`: logos change rarely, and a company may
gain a free logo. A recurring company or coin costs no request after its first issue.

**The stored artifact is the tile, not the thumbnail.** A white rounded card at twice its display size, the image
centred on it, the corners transparent, one optimised PNG of a few KB. A mail client in dark mode recolours
backgrounds but never an image's pixels, so a dark wordmark keeps its white ground in every client and theme — a
white table cell around a transparent logo was turned dark by a client's own dark mode in the prototype.
"""
import hashlib
import io
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from PIL import Image, ImageDraw

from finiexragengine.types.digest_types import CommonsFile, StoryImage

logger = logging.getLogger(__name__)

TILE_WIDTH, TILE_HEIGHT = 96, 52          # the tile as the issue shows it, in CSS pixels
_SCALE = 2                                # baked at twice that, for sharp screens
_FIT_WIDTH, _FIT_HEIGHT = 84, 36          # the image's box on the card, in CSS pixels
_RADIUS = 14                              # the card's corner radius, baked pixels
_OUTLINE = (217, 217, 217, 255)           # a faint outline, so a white card shows on a white page too
FILE_DAYS = 90
NONE_DAYS = 30


def bake_tile(data: bytes) -> bytes:
    """The tile for one image: a white rounded card with the image centred inside its box, as PNG bytes. Raises
    when the bytes are not an image Pillow can read — the caller treats that as no image."""
    width, height = TILE_WIDTH * _SCALE, TILE_HEIGHT * _SCALE
    card = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(card).rounded_rectangle((0, 0, width - 1, height - 1), radius=_RADIUS,
                                           fill=(255, 255, 255, 255), outline=_OUTLINE, width=_SCALE)
    with Image.open(io.BytesIO(data)) as source:
        picture = source.convert('RGBA')
    scale = min(_FIT_WIDTH * _SCALE / picture.width, _FIT_HEIGHT * _SCALE / picture.height)
    picture = picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))),
                             Image.LANCZOS)
    card.alpha_composite(picture, ((width - picture.width) // 2, (height - picture.height) // 2))
    out = io.BytesIO()
    card.save(out, format='PNG', optimize=True)
    return out.getvalue()


def subject_key(kind: str, name: str) -> str:
    return f'{kind}:{" ".join(name.split()).casefold()}'


class ImageCache:
    """Subjects and tiles on disk. Not shared between processes: only the worker process runs a briefing."""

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
        or None for "no free image". A stale or unknown subject is (False, None)."""
        entry = self._index.get(subject_key(kind, name))
        if entry is None:
            return False, None
        age = self._today() - date.fromisoformat(entry['checked'])
        tile = entry.get('tile')
        if tile is None:
            return age < timedelta(days=NONE_DAYS), None
        if age >= timedelta(days=FILE_DAYS) or not (self._folder / tile).exists():
            return False, None
        return True, self._image(kind, name, entry)

    def put(self, kind: str, name: str, found: Optional[CommonsFile]) -> Optional[StoryImage]:
        """Record what the resolver found — a file, which is baked into its tile here, or None for "no free image"
        — and return the image to show. Bytes that are no readable image are recorded as no image."""
        entry: Dict[str, Any] = {'checked': self._today().isoformat()}
        if found is not None:
            try:
                tile = bake_tile(found.data)
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                logger.warning('[BRIEFING] image %s unreadable (%s): no image', found.commons, type(exc).__name__)
                tile = None
            if tile is not None:
                self._folder.mkdir(parents=True, exist_ok=True)
                name_hash = hashlib.sha1(found.commons.encode('utf-8')).hexdigest()[:8]
                filename = f'tile_{found.item}_{name_hash}.png'
                (self._folder / filename).write_bytes(tile)
                entry.update(item=found.item, commons=found.commons, licence=found.licence, artist=found.artist,
                             tile=filename)
        self._index[subject_key(kind, name)] = entry
        return self._image(kind, name, entry) if 'tile' in entry else None

    def save(self) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        temporary = self._index_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self._index, indent=1, ensure_ascii=False, sort_keys=True), encoding='utf-8')
        temporary.replace(self._index_path)

    def _image(self, kind: str, name: str, entry: Dict[str, Any]) -> StoryImage:
        return StoryImage(kind=kind, subject=name, item=entry['item'], commons=entry['commons'],
                          licence=entry.get('licence', ''), artist=entry.get('artist', ''),
                          tile=self._folder / entry['tile'])
