"""Draw the README's picture of a briefing issue — invented stories, the real renderer, both themes.

The README shows what an issue looks like without showing a real one: a real issue names the newsletters a
deployment reads. This builds a short issue from invented stories (a fictional company, a fictional central bank),
renders it with the engine's own renderer as two correspondents wrote it, and screenshots it light and dark with
headless Chromium into `docs/assets/briefing_example_{light,dark}.png` — so the picture follows the renderer
whenever it changes.

    python -m scripts.docs.readme_briefing                         # the park's mascots (assets/mascot/)
    python -m scripts.docs.readme_briefing --set assets/example_mascot --co dash   # the example set

Needs `chromium` on the PATH (the dev image has it).
"""
import argparse
import base64
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence, Tuple

from PIL import Image, ImageChops

from finiexragengine.core.digest.briefing_renderer import render_issue
from finiexragengine.core.digest.mascot import Mascot
from finiexragengine.types.config_types.briefing_types import BriefingConfig, BriefingPersonaConfig
from finiexragengine.types.digest_types import (
    BriefingItem,
    BriefingSelection,
    BriefingText,
    EditorialLine,
    FieldReport,
    MascotShown,
    WrittenItem,
)

_MOMENT = datetime(2027, 1, 4, 5, 0, tzinfo=timezone.utc)          # Monday, 4 January, 06:00 in Berlin
_WIDTH = 760


def issue_page(directory: Path, co_character: str, roles: Tuple[str, str], theme: str) -> str:
    """The invented issue as one self-contained HTML page (its portraits as data: URIs)."""
    first, second = Mascot(directory), Mascot(directory, co_character)
    lead, co = first.name, second.name
    config = BriefingConfig(briefing_id='example', title='Finiex Briefing', timezone='Europe/Berlin', theme=theme,
                            prompt_version=12, persona=BriefingPersonaConfig(enabled=True, co={'enabled': True,
                                                                                                'character': co_character}))
    sent = datetime(2027, 1, 4, 5, 40, tzinfo=timezone.utc)
    selection = BriefingSelection(since=_MOMENT, until=_MOMENT, top=[
        BriefingItem(headline='', facts='', source_name='Example Daily', sent_at=sent, tag='Engine: cited',
                     state='cited'),
        BriefingItem(headline='', facts='', source_name='Example Daily', sent_at=sent),
        BriefingItem(headline='', facts='', source_name='Example Tech', sent_at=sent, tag='Engine: not flagged',
                     state='missed')])
    text = BriefingText(
        intro=('Good morning, the first Monday of the year brings a debut, a pause and a patch.\n\n'
               '- Lumen Robotics rose 12% on its first day of trading in New York.\n'
               '- The Bank of Examplia held its rate at 3% and kept the door open for spring.\n'
               '- Orbit Mail fixed a flaw that let one inbox read another\'s drafts.'),
        top=[WrittenItem(title='Lumen Robotics jumps 12% in its New York debut',
                         text=('Lumen Robotics, a maker of warehouse robots, priced its shares at $18 and closed its '
                               'first day at $20.16. The company raised $540 million, more than it had planned.'),
                         by='co'),
             WrittenItem(title='Bank of Examplia holds at 3% and points to a spring decision',
                         text=('The board voted 6–1 to leave its rate unchanged. Its statement dropped the word '
                               '"vigilant" for the first time in a year.'), by='co'),
             WrittenItem(title='Orbit Mail patches a flaw that exposed other users\' drafts',
                         text=('The bug affected shared inboxes only, the company said, and was open for nine days '
                               'before a researcher reported it.'), by='lead')],
        more=[], tech=[], tech_more=[], week_ahead=[], today=[], outcomes=[], mood='calm',
        field_report=FieldReport(section='top', index=0, place='New York', mood='confident',
                                 text=('My view: a 12% first day says as much about how few robot makers list as '
                                       'about Lumen itself. The test is its first earnings report, not its first '
                                       'day.')),
        handover=f'… and now over to {co}, who has just patched in from New York.',
        report_label=f'{co} · patched in from New York',
        editorial=[EditorialLine(speaker='lead', text='Three stories, one theme: the first number is rarely the '
                                                      'one that matters.'),
                   EditorialLine(speaker='co', text='Says the one who reads every number twice.'),
                   EditorialLine(speaker='lead', text='Three times, on a Monday.')])
    shown = MascotShown(intro=first.portrait(first.choose('calm'), 76), outro=first.portrait(first.sign_off(), 40),
                        name=lead, role=roles[0], co_name=co, co_role=roles[1],
                        co_report=second.portrait(second.on_location('New York', 'confident'), 76),
                        co_outro=second.portrait(second.sign_off(), 40), co_colour=second.colour)
    issue = render_issue(selection, text, config, _MOMENT, mascot=shown)
    page = issue.html
    for image in issue.images:
        page = page.replace(f'cid:{image.cid}', 'data:image/png;base64,' + base64.b64encode(image.data).decode())
    return page


def _screenshot(page: str, out: Path) -> None:
    """The page in headless Chromium, cut just below its last line."""
    with tempfile.TemporaryDirectory() as folder:
        source, shot = Path(folder) / 'issue.html', Path(folder) / 'shot.png'
        source.write_text(page, encoding='utf-8')
        subprocess.run(['chromium', '--headless=new', '--no-sandbox', '--disable-gpu', '--hide-scrollbars',
                        '--force-device-scale-factor=1', f'--window-size={_WIDTH},2400', f'--screenshot={shot}',
                        source.as_uri()], check=True, capture_output=True)
        with Image.open(shot) as image:
            page = image.convert('RGB')
        # everything that differs from the page's ground by more than a shade is drawn; cut a margin below it
        ground = Image.new('RGB', page.size, page.getpixel((2, 2)))
        drawn = ImageChops.difference(page, ground).convert('L').point(lambda value: 255 if value > 10 else 0)
        bottom = drawn.getbbox()[3]
        page.crop((0, 0, _WIDTH, min(page.height, bottom + 24))).save(out, optimize=True)


def main(argv: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description="Draw the README's picture of a briefing issue")
    parser.add_argument('--set', type=Path, default=Path('assets/mascot'), help='the mascot set (default assets/mascot)')
    parser.add_argument('--co', default='pipette', help='the second correspondent\'s character id (default pipette)')
    parser.add_argument('--role', default='AI correspondent', help='the lead correspondent\'s role')
    parser.add_argument('--co-role', default='AI foreign correspondent', help='the second correspondent\'s role')
    parser.add_argument('--out', type=Path, default=Path('docs/assets'), help='where the pictures go')
    args = parser.parse_args(list(argv) or None)
    for theme in ('light', 'dark'):
        out = args.out / f'briefing_example_{theme}.png'
        _screenshot(issue_page(args.set, args.co, (args.role, args.co_role), theme), out)
        print(f'{out} · {out.stat().st_size / 1024:.0f} KB')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
