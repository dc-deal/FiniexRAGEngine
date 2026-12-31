"""The briefing's image cache — a subject resolved once, its tile baked once.

The tile is what the issue shows: a white card with transparent corners, so a client's dark mode, which recolours
backgrounds but never pixels, cannot darken a logo's ground. A person is a round crop; two subjects share a larger
split tile. "No free image" is cached too, for a shorter time.
"""
import io
from datetime import date, timedelta

from PIL import Image

from finiexragengine.core.digest.image_cache import FILE_DAYS, NONE_DAYS, ImageCache, bake_split, bake_tile
from finiexragengine.types.digest_types import CommonsFile


def _png(width: int = 200, height: int = 50, colour: tuple = (20, 20, 20, 255)) -> bytes:
    """A dark wordmark-like picture on a transparent ground."""
    picture = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    picture.paste(colour, (10, 10, width - 10, height - 10))
    out = io.BytesIO()
    picture.save(out, format='PNG')
    return out.getvalue()


def _photo() -> bytes:
    """An upright portrait photo, solid, no transparency."""
    out = io.BytesIO()
    Image.new('RGB', (300, 400), (180, 120, 90)).save(out, format='JPEG')
    return out.getvalue()


def _file(item: str = 'Q1', data: bytes = b'') -> CommonsFile:
    return CommonsFile(item=item, commons=f'Example {item}.svg', licence='Public domain', artist='', data=data or _png())


def _rgba(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as tile:
        return tile.convert('RGBA')


def test_the_tile_is_a_white_card_with_transparent_corners_and_the_image_centred():
    tile = _rgba(bake_tile(_png()))
    assert tile.size == (192, 104)                                  # twice the 96 × 52 the issue shows
    assert tile.getpixel((0, 0))[3] == 0                            # a rounded corner: transparent
    assert tile.getpixel((6, 52)) == (255, 255, 255, 255)           # the card: white, opaque
    assert tile.getpixel((96, 52))[:3] == (20, 20, 20)              # the image, in the middle


def test_a_person_is_a_round_crop_never_the_upright_photo():
    tile = _rgba(bake_tile(_photo(), 'person'))
    face = tile.getpixel((96, 52))[:3]                              # the face, centred (JPEG: within a few levels)
    assert all(abs(got - want) <= 4 for got, want in zip(face, (180, 120, 90)))
    # The circle's bounding square, outside the circle: the white card, not the photo's corner.
    assert tile.getpixel((96 - 38, 52 - 38))[:3] == (255, 255, 255)


def test_a_split_tile_is_larger_with_the_first_subject_top_left_and_the_second_bottom_right():
    tile = _rgba(bake_split((_png(colour=(200, 0, 0, 255)), 'company'), (_png(colour=(0, 0, 200, 255)), 'company')))
    assert tile.size == (240, 128)                                  # twice the 120 × 64 the issue shows
    assert tile.getpixel((40, 30))[:3] == (200, 0, 0)               # top left: the first
    assert tile.getpixel((200, 100))[:3] == (0, 0, 200)             # bottom right: the second
    assert tile.getpixel((40, 100))[:3] == (255, 255, 255)          # the other corners stay card


def test_a_subject_is_kept_with_its_thumbnail_and_tile_and_answered_from_disk_until_it_is_old(tmp_path):
    today = [date(2026, 12, 5)]
    cache = ImageCache(tmp_path, today=lambda: today[0])
    image = cache.put('company', 'Example  Corp', _file())
    assert image is not None and image.tile.exists() and image.raw.exists()
    assert image.tile.name.startswith('tile_Q1_') and image.raw.name.endswith('.png')
    cache.save()

    again = ImageCache(tmp_path, today=lambda: today[0])                # a new process reads the index
    fresh, cached = again.get('company', 'example corp')               # the key ignores case and spacing
    assert fresh and cached is not None and cached.commons == 'Example Q1.svg' and cached.licence == 'Public domain'
    tile = again.tile_for([cached])
    assert (tile.path, tile.width, tile.height) == (cached.tile, 96, 52)
    today[0] += timedelta(days=FILE_DAYS)
    assert again.get('company', 'Example Corp') == (False, None)       # old: fetched again


def test_no_free_image_is_cached_shorter_and_a_lost_file_or_an_entry_without_a_thumbnail_is_fetched_again(tmp_path):
    today = [date(2026, 12, 5)]
    cache = ImageCache(tmp_path, today=lambda: today[0])
    assert cache.put('company', 'Nameless', None) is None
    assert cache.get('company', 'Nameless') == (True, None)            # known: no free image
    today[0] += timedelta(days=NONE_DAYS)
    assert cache.get('company', 'Nameless') == (False, None)           # asked again

    image = cache.put('symbol', 'Coin', _file('Q8'))
    image.raw.unlink()
    assert cache.get('symbol', 'Coin') == (False, None)                # a split tile would need it
    cache.save()
    index = (tmp_path / 'index.json').read_text(encoding='utf-8').replace('"raw"', '"old_field"')
    (tmp_path / 'index.json').write_text(index, encoding='utf-8')     # an entry written before thumbnails were kept
    assert ImageCache(tmp_path, today=lambda: today[0]).get('symbol', 'Coin') == (False, None)


def test_an_answer_found_under_an_older_rule_is_asked_again_a_portrait_kept(tmp_path):
    cache = ImageCache(tmp_path)
    cache.put('product', 'Exa 4', _file('Q30'))
    cache.put('symbol', 'Coin', _file('Q8'))
    cache.put('company', 'Example Corp', _file('Q1'))
    cache.put('person', 'Jane Doe', _file('Q3'))
    cache.save()
    index = (tmp_path / 'index.json').read_text(encoding='utf-8').replace('"rule": 3', '"rule": 2')
    (tmp_path / 'index.json').write_text(index, encoding='utf-8')
    older = ImageCache(tmp_path)
    for kind, name in (('product', 'Exa 4'), ('symbol', 'Coin'), ('company', 'Example Corp')):
        assert older.get(kind, name) == (False, None)                   # re-checked under the category rule
    assert older.get('person', 'Jane Doe')[0]                           # a portrait's rule did not change


def test_bytes_that_are_no_image_count_as_no_image_and_a_damaged_index_starts_empty(tmp_path):
    cache = ImageCache(tmp_path)
    broken = CommonsFile(item='Q1', commons='Broken.svg', licence='', artist='', data=b'<html>not an image</html>')
    assert cache.put('company', 'Broken', broken) is None
    assert cache.get('company', 'Broken') == (True, None)
    (tmp_path / 'index.json').write_text('{not json', encoding='utf-8')
    assert ImageCache(tmp_path).get('company', 'Broken') == (False, None)
