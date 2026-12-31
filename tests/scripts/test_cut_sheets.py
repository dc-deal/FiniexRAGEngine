"""The mascot's cutting tool (`scripts/mascot/cut_sheets.py`, 2026-12-19): figures found in reading order with
their marks, a figure filled before it is cut (an enclosed white area and an open bust stay solid), the ground
transparent — and the published set cut again from its sheets, pixel for pixel, where it is cloned. A development
tool: skipped where its numpy and scipy are not installed."""
import hashlib
import json
import shutil
from pathlib import Path

import pytest

pytest.importorskip('scipy')
import numpy as np                                                         # noqa: E402
from PIL import Image, ImageDraw                                           # noqa: E402

from scripts.mascot.cut_sheets import cut_set, find_figures, main         # noqa: E402

_ASSETS = Path(__file__).resolve().parents[2] / 'assets' / 'mascot'
# The published set is its own repository, cloned into `assets/mascot/` (2026-12-20): where it is not cloned, the tests
# that read it are skipped, and where it is, every file it lists must be there.
_PUBLISHED = pytest.mark.skipif(not (_ASSETS / 'index.json').is_file(),
                                reason='the mascot set is not cloned into assets/mascot')


def _sheet() -> Image.Image:
    """A ring with white inside and a mark beside it, and a bust open at the bottom whose white chest meets the
    ground."""
    sheet = Image.new('RGB', (420, 220), 'white')
    draw = ImageDraw.Draw(sheet)
    draw.ellipse([40, 40, 140, 140], fill=(10, 20, 60))
    draw.ellipse([65, 65, 115, 115], fill='white')                       # the forehead's highlight
    draw.rectangle([150, 30, 160, 40], fill=(10, 20, 60))                 # a sparkle
    draw.rectangle([250, 40, 360, 52], fill=(10, 20, 60))                 # the bust: a head bar …
    draw.rectangle([250, 40, 262, 180], fill=(10, 20, 60))                # … and two sides, open below
    draw.rectangle([348, 40, 360, 180], fill=(10, 20, 60))
    return sheet


def test_figures_are_found_in_reading_order_with_their_marks():
    boxes = find_figures(np.asarray(_sheet()), min_area=1000, merge_px=40)
    assert boxes == [(40, 30, 161, 141), (250, 40, 361, 181)]             # the sparkle joined the ring
    assert find_figures(np.asarray(_sheet()), min_area=1000, merge_px=5)[0] == (40, 40, 141, 141)


def test_a_region_inside_a_figure_belongs_to_it_and_is_no_figure_of_its_own():
    """A visor kept apart from its helmet's outline by a white rim is a large region of its own — still the same
    figure (an image-chat sheet, 2026-12-20, counted 15 figures for 12)."""
    sheet = Image.new('RGB', (200, 180), 'white')
    draw = ImageDraw.Draw(sheet)
    draw.ellipse([40, 40, 140, 140], fill=(10, 20, 60))                  # the helmet's outline …
    draw.ellipse([55, 55, 125, 125], fill='white')                        # … its white rim …
    draw.ellipse([70, 70, 110, 110], fill=(10, 20, 60))                   # … and the visor, touching neither
    assert find_figures(np.asarray(sheet), min_area=1000, merge_px=5) == [(40, 40, 141, 141)]


def test_rows_go_by_the_bottom_edge_so_a_cloud_above_a_head_keeps_its_figure_in_its_row():
    """An exploding head's cloud lifted a figure's top edge into the row above and swapped two figures (2026-12-20);
    the busts of a row end on one straight cut."""
    sheet = Image.new('RGB', (400, 420), 'white')
    draw = ImageDraw.Draw(sheet)
    for x0, y0, x1, y1 in ((20, 80, 170, 190), (220, 80, 370, 190),        # the first row
                           (20, 290, 170, 400), (220, 240, 370, 400)):     # the second; the right one with a cloud
        draw.rectangle([x0, y0, x1, y1], fill=(10, 20, 60))
    assert find_figures(np.asarray(sheet), min_area=1000) == [
        (20, 80, 171, 191), (220, 80, 371, 191), (20, 290, 171, 401), (220, 240, 371, 401)]


def test_figures_closer_than_the_bridge_are_found_and_cut_with_a_lighter_closing(tmp_path):
    """Two busts 3 px apart are one region after bridging 4 px; with `closing` 1, recorded in their entries, they
    are two, and each is cut whole."""
    sheet = Image.new('RGB', (200, 260), 'white')
    draw = ImageDraw.Draw(sheet)
    draw.rectangle([20, 20, 180, 120], fill=(10, 20, 60))
    draw.rectangle([20, 124, 180, 240], fill=(10, 20, 60))               # rows 121–123 white between them
    assert len(find_figures(np.asarray(sheet), min_area=1000)) == 1
    upper, lower = find_figures(np.asarray(sheet), min_area=1000, closing=1)
    assert (upper, lower) == ((20, 20, 181, 121), (20, 124, 181, 241))
    (tmp_path / 'sources').mkdir()
    sheet.save(tmp_path / 'sources' / 'sheet.png')
    index = {'assets': [{'id': f'emotes.{name}', 'file': f'emotes/{name}.png', 'category': 'emote',
                         'source': 'sheet.png', 'box': list(box), 'closing': 1}
                        for name, box in (('upper', upper), ('lower', lower))]}
    (tmp_path / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    cut_set(tmp_path)
    for name, height in (('upper', 101), ('lower', 117)):
        picture = np.asarray(Image.open(tmp_path / 'emotes' / f'{name}.png'))
        solid = np.nonzero(picture[..., 3].any(axis=1))[0]
        assert solid.max() - solid.min() + 1 == height                    # the bust itself, not its neighbour's edge


def test_a_figure_is_filled_before_it_is_cut_and_the_ground_goes(tmp_path):
    (tmp_path / 'sources').mkdir()
    _sheet().save(tmp_path / 'sources' / 'sheet.png')
    index = {'persona': {'name': 'Kit'}, 'assets': [
        {'id': 'emotes.ring', 'file': 'emotes/ring.png', 'category': 'emote', 'source': 'sheet.png',
         'box': [40, 30, 161, 141]},
        {'id': 'emotes.bust', 'file': 'emotes/bust.png', 'category': 'emote', 'source': 'sheet.png',
         'box': [250, 40, 361, 181]}]}
    (tmp_path / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    assets = cut_set(tmp_path)
    ring = np.asarray(Image.open(tmp_path / 'emotes' / 'ring.png'))
    bust = np.asarray(Image.open(tmp_path / 'emotes' / 'bust.png'))
    # Cut with a 6 px margin: the ring's centre (90, 90) sits at (56, 66) in its picture.
    assert ring[66, 56, 3] == 255 and tuple(ring[66, 56, :3]) == (255, 255, 255)   # white inside, solid
    assert ring[0, 0, 3] == 0 and ring[-1, -1, 3] == 0                              # the ground is gone
    assert bust[80, 61, 3] == 255                                                   # the open chest, closed
    assert bust[0, 0, 3] == 0
    written = json.loads((tmp_path / 'index.json').read_text(encoding='utf-8'))['assets']
    assert written[0]['size'] == list(Image.open(tmp_path / 'emotes' / 'ring.png').size)
    assert all(entry['bytes'] > 0 for entry in written) and len(assets) == 2
    # The hash of the file as cut: what the engine counts every served file against at boot.
    assert written[1]['sha256'] == hashlib.sha256((tmp_path / 'emotes' / 'bust.png').read_bytes()).hexdigest()


@_PUBLISHED
def test_the_published_set_is_cut_again_from_its_sheets_pixel_for_pixel(tmp_path):
    copy = tmp_path / 'mascot'
    shutil.copytree(_ASSETS, copy, ignore=shutil.ignore_patterns('.git'))
    # Unoptimised: the same pixels in a tenth of the time — the optimised encoding is most of a set's cut.
    assert main(['cut', '--set', str(copy), '--fast', '--check', str(tmp_path / 'check.png')]) == 0
    index = json.loads((_ASSETS / 'index.json').read_text(encoding='utf-8'))
    for asset in index['assets']:
        before = np.asarray(Image.open(_ASSETS / asset['file']).convert('RGBA'))
        after = np.asarray(Image.open(copy / asset['file']).convert('RGBA'))
        assert before.shape == after.shape and (before == after).all(), asset['id']
    assert Image.open(tmp_path / 'check.png').size[1] == 3 * (96 + 16)
