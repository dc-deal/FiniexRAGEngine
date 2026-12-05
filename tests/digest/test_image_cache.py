"""The briefing's image cache — a subject resolved once, its image baked into a tile once.

The tile is the stored artifact: a white card with transparent corners, so a client's dark mode, which recolours
backgrounds but never pixels, cannot darken a logo's ground. "No free image" is cached too, for a shorter time.
"""
import io
from datetime import date, timedelta

from PIL import Image

from finiexragengine.core.digest.image_cache import FILE_DAYS, NONE_DAYS, ImageCache, bake_tile
from finiexragengine.types.digest_types import CommonsFile


def _png(width: int = 200, height: int = 50) -> bytes:
    """A dark wordmark-like picture on a transparent ground."""
    picture = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    picture.paste((20, 20, 20, 255), (10, 10, width - 10, height - 10))
    out = io.BytesIO()
    picture.save(out, format='PNG')
    return out.getvalue()


def _file(item: str = 'Q1') -> CommonsFile:
    return CommonsFile(item=item, commons='Example logo.svg', licence='Public domain', artist='', data=_png())


def test_the_tile_is_a_white_card_with_transparent_corners_and_the_image_centred():
    with Image.open(io.BytesIO(bake_tile(_png()))) as tile:
        rgba = tile.convert('RGBA')
        assert rgba.size == (192, 104)                                  # twice the 96 × 52 the issue shows
        assert rgba.getpixel((0, 0))[3] == 0                            # a rounded corner: transparent
        assert rgba.getpixel((6, 52)) == (255, 255, 255, 255)           # the card: white, opaque
        assert rgba.getpixel((96, 52))[:3] == (20, 20, 20)              # the image, in the middle


def test_a_subject_is_kept_with_its_tile_and_answered_from_disk_until_it_is_old(tmp_path):
    today = [date(2026, 12, 5)]
    cache = ImageCache(tmp_path, today=lambda: today[0])
    image = cache.put('company', 'Example  Corp', _file())
    assert image is not None and image.tile.exists() and image.tile.name.startswith('tile_Q1_')
    cache.save()

    again = ImageCache(tmp_path, today=lambda: today[0])                # a new process reads the index
    fresh, cached = again.get('company', 'example corp')               # the key ignores case and spacing
    assert fresh and cached is not None and cached.commons == 'Example logo.svg' and cached.licence == 'Public domain'
    today[0] += timedelta(days=FILE_DAYS)
    assert again.get('company', 'Example Corp') == (False, None)       # old: fetched again


def test_no_free_image_is_cached_for_a_shorter_time_and_a_lost_tile_is_fetched_again(tmp_path):
    today = [date(2026, 12, 5)]
    cache = ImageCache(tmp_path, today=lambda: today[0])
    assert cache.put('company', 'Nameless', None) is None
    assert cache.get('company', 'Nameless') == (True, None)            # known: no free image
    today[0] += timedelta(days=NONE_DAYS)
    assert cache.get('company', 'Nameless') == (False, None)           # asked again

    image = cache.put('symbol', 'Coin', _file('Q8'))
    image.tile.unlink()
    assert cache.get('symbol', 'Coin') == (False, None)


def test_bytes_that_are_no_image_count_as_no_image_and_a_damaged_index_starts_empty(tmp_path):
    cache = ImageCache(tmp_path)
    broken = CommonsFile(item='Q1', commons='Broken.svg', licence='', artist='', data=b'<html>not an image</html>')
    assert cache.put('company', 'Broken', broken) is None
    assert cache.get('company', 'Broken') == (True, None)
    (tmp_path / 'index.json').write_text('{not json', encoding='utf-8')
    assert ImageCache(tmp_path).get('company', 'Broken') == (False, None)
