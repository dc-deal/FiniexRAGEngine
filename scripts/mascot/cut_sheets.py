"""Cut the mascot's pictures from the sheets an image generator drew — and cut them again.

The set in `assets/mascot/` — its own repository, cloned into the engine's tree — is cut by program from generated
sheets (`sources/`; the brief for the next round is `GENERATION_BRIEF.md`). Every picture's index entry names its
sheet (`source`) and the region it was cut from (`box`), so the whole set can be cut again whenever the method
improves. It did on its first day: the first cut left holes wherever a figure encloses white (a forehead's
highlight), visible on a dark ground.

    python -m scripts.mascot.cut_sheets find assets/mascot/sources/<sheet>.png --preview <file.png>
    python -m scripts.mascot.cut_sheets cut --set assets/mascot --check <file.png>

`cut --fast` writes the same pixels unoptimised, in a tenth of the time — for a check, never for a publish. `find`
numbers the figures of a new sheet, left to right and top to bottom, prints their boxes as JSON — the start
of the index entries for a new round — and draws the numbers onto a preview. `cut` cuts every entry of the index
from its sheet and box, writes the files and rewrites each entry's `size`, `bytes` and `sha256`; `--check` draws every
picture on dark, magenta and white, where any hole shows at once.

The method:
1. a figure is one of the sheet's connected regions, found after bridging breaks of up to 4 px in an anti-aliased
   outline (`closing` 2); a small mark beside it (a sparkle, a question mark) joins the nearest figure. Figures that
   come closer to each other than that are found and cut with `closing` 1 (`find --closing 1`, and the entries
   record it), which bridges 2 px. Figures are numbered row by row, a row being the figures whose bottom edges meet
   — the straight cut a bust ends on — since a cloud or a halo above a head moves its top edge;
2. each figure is filled before it is cut: the white areas it encloses belong to it. A bust whose white chest fades
   into the white ground has no outline at the bottom, so its lowest row is closed with a straight edge first —
   the sticker's cut;
3. the white ground (every channel at least 215) becomes transparent from the border inwards, and only through
   openings wider than 6 px, so a gap in an outline does not let it in; a small inlet of ground that this leaves
   (between two fingers) is cleared as well;
4. a scene or lettering (`hero`, `brand`) is kept whole: only its ground goes;
5. an entry with `derived_from` is made from another picture: the wordmark for a dark ground turns the navy
   letters white and keeps the red rule.

Needs numpy and scipy (`scripts/mascot/requirements.txt`), which the engine itself does not.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

Box = Tuple[int, int, int, int]

_CONTENT_BELOW = 236            # a pixel darker than this in any channel is drawing, not ground
_GROUND_FROM = 215              # a pixel at least this light in every channel may be ground
_OPENING_PX = 3                 # the ground passes only through openings wider than twice this
_INLET_PX = 250                 # a pocket of ground left inside an opening this small is cleared too
_MARK_MIN_PX = 30               # a speck smaller than this is noise, not a mark
_CLOSING = 2                    # breaks in an outline bridged before regions are found: up to twice this, in px
_FIGURE_PAD = 6                 # the margin a figure is cut with
_WHOLE_PAD = 8                  # the margin a whole region is cut with
_WHOLE = ('hero', 'brand')      # categories kept whole
_NAVY_LUMINANCE = 0.299 * 6 + 0.587 * 20 + 0.114 * 43     # the wordmark's letters (#06142b)


def _disk(radius: int) -> np.ndarray:
    y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    return x * x + y * y <= radius * radius


def ground_mask(crop: np.ndarray, opening_px: int = _OPENING_PX, inlet_px: int = _INLET_PX) -> np.ndarray:
    """The white ground of a crop, reached from its border through openings wider than `2 * opening_px` only. A plain
    flood fill would run through any gap in an outline and empty the white areas inside the figure."""
    white = crop.min(axis=2) >= _GROUND_FROM
    core = ndimage.binary_erosion(white, structure=_disk(opening_px), border_value=1)
    labels, _count = ndimage.label(core)
    edge = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))) - {0}
    ground = ndimage.binary_dilation(np.isin(labels, list(edge)), structure=_disk(opening_px + 1)) & white
    rest, count = ndimage.label(white & ~ground)
    if count:
        sizes = ndimage.sum(np.ones_like(rest), rest, range(1, count + 1))
        touching = np.unique(rest[ndimage.binary_dilation(ground) & (rest > 0)])
        ground |= np.isin(rest, [i for i in touching if sizes[i - 1] <= inlet_px])
    return ground


def _components(rgb: np.ndarray, closing: int = _CLOSING) -> Tuple[np.ndarray, int, np.ndarray]:
    """The sheet's drawn regions: labels, their count and each one's drawn area."""
    content = rgb.min(axis=2) < _CONTENT_BELOW
    labels, count = ndimage.label(ndimage.binary_closing(content, iterations=closing))
    areas = ndimage.sum(content, labels, range(1, count + 1))
    return labels, count, areas


def find_figures(rgb: np.ndarray, min_area: int = 8000, merge_px: int = 90, closing: int = _CLOSING) -> List[Box]:
    """The figures of a sheet as boxes, in reading order. A region of at least `min_area` drawn pixels is a figure,
    unless it lies wholly inside another one's box — a visor that a white rim keeps apart from its helmet's outline
    is part of that figure, not one of its own; a smaller region joins the nearest figure within `merge_px`, or is
    left out."""
    labels, count, areas = _components(rgb, closing)
    boxes = ndimage.find_objects(labels)
    big = [i for i in range(count) if areas[i] >= min_area]
    if not big:
        return []

    def gap(a: Tuple[slice, slice], b: Tuple[slice, slice]) -> float:
        dy = max(0, max(a[0].start, b[0].start) - min(a[0].stop, b[0].stop))
        dx = max(0, max(a[1].start, b[1].start) - min(a[1].stop, b[1].stop))
        return (dx * dx + dy * dy) ** 0.5

    def within(inner: Tuple[slice, slice], outer: Tuple[slice, slice]) -> bool:
        return (outer[0].start <= inner[0].start and inner[0].stop <= outer[0].stop
                and outer[1].start <= inner[1].start and inner[1].stop <= outer[1].stop)

    def size(k: int) -> int:
        return (boxes[k][0].stop - boxes[k][0].start) * (boxes[k][1].stop - boxes[k][1].start)

    members: Dict[int, List[int]] = {}
    for i in sorted(big, key=size, reverse=True):              # the largest first, so a host is always seen first
        host = next((j for j in members if within(boxes[i], boxes[j])), None)
        if host is None:
            members[i] = [i]
        else:
            members[host].append(i)
    for i in range(count):
        if _MARK_MIN_PX < areas[i] < min_area:
            near = min(members, key=lambda j: gap(boxes[i], boxes[j]))
            if gap(boxes[i], boxes[near]) <= merge_px:
                members[near].append(i)
    found: List[Box] = []
    for group in members.values():
        ys, xs = np.nonzero(np.isin(labels, [m + 1 for m in group]))
        found.append((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    return _reading_order(found)


def _reading_order(boxes: List[Box]) -> List[Box]:
    """Left to right, then top to bottom. A row is the boxes whose bottom edges lie within a third of the median
    height of each other: the busts of a row end on one straight cut, while a cloud, a halo or sleeping 'z's above a
    head lift its top edge (an exploding head's cloud put a figure into the row above, 2026-12-20)."""
    if not boxes:
        return []
    heights = sorted(box[3] - box[1] for box in boxes)
    tolerance = heights[len(heights) // 2] / 3
    rows: List[List[Box]] = []
    for box in sorted(boxes, key=lambda b: b[3]):
        if rows and box[3] - rows[-1][0][3] <= tolerance:
            rows[-1].append(box)
        else:
            rows.append([box])
    return [box for row in rows for box in sorted(row, key=lambda b: b[0])]


def _figure_mask(rgb: np.ndarray, box: Box, closing: int = _CLOSING,
                 components: Optional[Tuple[np.ndarray, int, np.ndarray]] = None) -> np.ndarray:
    """The figure inside `box`: every drawn region (larger than a speck) that lies wholly inside it — a neighbour's
    sliver reaching into the box is not part of it. `components` are the sheet's regions when the caller has them
    already: labelling a whole sheet costs more than cutting a figure from it."""
    labels, count, areas = components if components is not None else _components(rgb, closing)
    x0, y0, x1, y1 = box
    inside: List[int] = []
    for index, found in enumerate(ndimage.find_objects(labels)):
        if found is None or areas[index] <= _MARK_MIN_PX:
            continue
        ys, xs = found
        if x0 <= xs.start and xs.stop <= x1 and y0 <= ys.start and ys.stop <= y1:
            inside.append(index + 1)
    return np.isin(labels, inside)


def _silhouette(mask: np.ndarray) -> np.ndarray:
    """The figure with everything it encloses; its lowest row closed first, so an open bust fills too."""
    closed = mask.copy()
    ys, _xs = np.nonzero(mask)
    bottom = ys.max()
    columns = np.nonzero(mask[max(0, bottom - 12):bottom + 1].any(axis=0))[0]
    closed[bottom, columns.min():columns.max() + 1] = True
    return ndimage.binary_fill_holes(closed)


def cut_figure(rgb: np.ndarray, box: Box, mask: np.ndarray, pad: int = _FIGURE_PAD) -> Image.Image:
    """One figure, transparent around it and solid inside; a neighbour's edge within the margin goes too."""
    height, width = rgb.shape[:2]
    x0, y0, x1, y1 = box
    x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(width, x1 + pad), min(height, y1 + pad)
    crop = rgb[y0:y1, x0:x1]
    figure = _silhouette(mask[y0:y1, x0:x1])
    keep = ndimage.binary_dilation(figure, iterations=pad)
    neighbour = (crop.min(axis=2) < _CONTENT_BELOW) & ~figure
    clear = crop.copy()
    clear[neighbour] = 255                  # as ground, so a narrow gap between the two opens to the border too
    ground = ground_mask(clear) & ~figure
    alpha = np.where(ground | ~keep | neighbour, 0, 255).astype(np.uint8)
    return Image.fromarray(np.dstack([crop, alpha]), 'RGBA')


def cut_whole(rgb: np.ndarray, box: Box, pad: int = _WHOLE_PAD) -> Image.Image:
    """A region kept whole: only the white ground connected to its border goes."""
    x0, y0, x1, y1 = box
    crop = rgb[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad]
    alpha = np.where(ground_mask(crop), 0, 255).astype(np.uint8)
    return Image.fromarray(np.dstack([crop, alpha]), 'RGBA')


def for_dark_ground(wordmark: Image.Image) -> Image.Image:
    """The wordmark for a dark ground: the navy letters white, their opacity from their darkness so the anti-aliased
    edges stay clean; the red rule as it is."""
    a = np.asarray(wordmark.convert('RGBA')).astype(np.float32)
    r, g, b, alpha = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    red = (r > g + 60) & (r > b + 60)
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    out = np.zeros_like(a)
    out[..., :3] = 255
    out[..., 3] = np.clip((255 - luminance) / (255 - _NAVY_LUMINANCE), 0, 1) * alpha
    out[red] = a[red]
    return Image.fromarray(out.astype(np.uint8))


def cut_set(directory: Path, optimize: bool = True) -> List[Dict[str, Any]]:
    """Cut every entry of `directory/index.json` from its sheet in `directory/sources/`, write the pictures and the
    index's `size`, `bytes` and `sha256`. Derived entries come last, from the pictures they are derived from.
    `optimize` off writes the same pixels in a fraction of the time (the optimised encoding is most of a set's cut),
    for a check of the pixels; a published set is written optimised."""
    index_path = directory / 'index.json'
    index = json.loads(index_path.read_text(encoding='utf-8'))
    sheets: Dict[str, np.ndarray] = {}
    regions: Dict[Tuple[str, int], Tuple[np.ndarray, int, np.ndarray]] = {}     # each sheet labelled once per closing
    made: Dict[str, Image.Image] = {}
    assets: List[Dict[str, Any]] = index['assets']
    for asset in sorted(assets, key=lambda entry: bool(entry.get('derived_from'))):
        if asset.get('derived_from'):
            image = for_dark_ground(made[asset['derived_from']])
        else:
            source = asset['source']
            if source not in sheets:
                sheets[source] = np.asarray(Image.open(directory / 'sources' / source).convert('RGB'))
            rgb = sheets[source]
            box: Box = tuple(asset['box'])          # type: ignore[assignment]
            if asset['category'] in _WHOLE:
                image = cut_whole(rgb, box)
            else:
                closing = asset.get('closing', _CLOSING)
                if (source, closing) not in regions:
                    regions[(source, closing)] = _components(rgb, closing)
                image = cut_figure(rgb, box, _figure_mask(rgb, box, closing, regions[(source, closing)]))
        made[asset['id']] = image
        path = directory / asset['file']
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, optimize=optimize)
        asset['size'] = list(image.size)
        asset['bytes'] = path.stat().st_size
        # The file as cut: the engine compares what it serves with this at boot, so a picture from another cut, or a
        # missing one, is counted rather than served unnoticed.
        asset['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    index_path.write_text(json.dumps(index, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    return assets


def check_sheet(directory: Path, assets: Sequence[Dict[str, Any]], out: Path, height: int = 96) -> None:
    """Every picture on dark, magenta and white, one row each: a hole or a halo shows at once."""
    pictures = []
    for asset in assets:
        image = Image.open(directory / asset['file']).convert('RGBA')
        image.thumbnail((height * 3, height), Image.LANCZOS)
        pictures.append(image)
    width = sum(picture.width + 12 for picture in pictures) + 12
    sheet = Image.new('RGB', (width, 3 * (height + 16)), '#1c1c1c')
    for row, ground in enumerate(('#1c1c1c', '#ff00ff', '#ffffff')):
        sheet.paste(Image.new('RGB', (width, height + 16), ground), (0, row * (height + 16)))
        x = 12
        for picture in pictures:
            sheet.paste(picture, (x, row * (height + 16) + 8), picture)
            x += picture.width + 12
    sheet.save(out)


def preview(sheet: Path, boxes: Sequence[Box], out: Path) -> None:
    """The sheet with each figure's box and number drawn on it."""
    image = Image.open(sheet).convert('RGB')
    draw = ImageDraw.Draw(image)
    for number, (x0, y0, x1, y1) in enumerate(boxes):
        draw.rectangle([x0, y0, x1, y1], outline=(255, 0, 255), width=3)
        draw.text((x0 + 6, y0 + 4), str(number), fill=(255, 0, 255))
    image.save(out)


def main(argv: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description="Cut the mascot's pictures from its generated sheets")
    commands = parser.add_subparsers(dest='command', required=True)
    finding = commands.add_parser('find', help="number a sheet's figures and print their boxes")
    finding.add_argument('sheet', type=Path)
    finding.add_argument('--min-area', type=int, default=8000, help='drawn pixels that make a figure (default 8000)')
    finding.add_argument('--merge-px', type=int, default=90, help='how far a small mark joins a figure (default 90)')
    finding.add_argument('--closing', type=int, default=_CLOSING,
                         help='outline breaks bridged, up to twice this in px (default 2; 1 where figures nearly touch)')
    finding.add_argument('--preview', type=Path, help='write the sheet with numbered boxes here')
    cutting = commands.add_parser('cut', help='cut every index entry again from its sheet and box')
    cutting.add_argument('--set', type=Path, default=Path('assets/mascot'), help='the set (default assets/mascot)')
    cutting.add_argument('--check', type=Path, help='write every picture on dark, magenta and white here')
    cutting.add_argument('--fast', action='store_true',
                         help='write the pictures unoptimised: same pixels, larger files (a check, never a publish)')
    args = parser.parse_args(list(argv) or None)
    if args.command == 'find':
        boxes = find_figures(np.asarray(Image.open(args.sheet).convert('RGB')), args.min_area, args.merge_px,
                             args.closing)
        closing = {} if args.closing == _CLOSING else {'closing': args.closing}
        print(json.dumps([{'figure': number, 'source': args.sheet.name, 'box': list(box), **closing}
                          for number, box in enumerate(boxes)], indent=1))
        if args.preview:
            preview(args.sheet, boxes, args.preview)
        print(f'{len(boxes)} figures', file=sys.stderr)
        return 0
    assets = cut_set(args.set, optimize=not args.fast)
    print(f'{len(assets)} pictures cut · {sum(asset["bytes"] for asset in assets) // 1024} KB', file=sys.stderr)
    if args.check:
        check_sheet(args.set, assets, args.check)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
