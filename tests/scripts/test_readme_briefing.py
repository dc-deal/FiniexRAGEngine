"""The README's picture of an issue: the invented issue still renders with the engine's renderer.

The screenshot itself needs Chromium and is not taken here; what can drift unseen is the page the script builds —
a renamed field in the answer models or the mascot's view would break the script only when someone next runs it.
"""
from pathlib import Path

import pytest

from scripts.docs.readme_briefing import issue_page

_EXAMPLE = Path(__file__).resolve().parents[2] / 'assets' / 'example_mascot'


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_the_invented_issue_renders_with_both_correspondents_and_every_picture_inlined(theme: str) -> None:
    page = issue_page(_EXAMPLE, 'dash', ('Example correspondent', 'Example field correspondent'), theme)

    # every portrait travels inside the page, none is left as a mail attachment reference
    assert 'cid:' not in page
    assert page.count('data:image/png;base64,') == 4          # the byline, the report, the two signatures
    # both correspondents: the handover, the report's bar in Dash's colour, the editorial's speakers
    assert '… and now over to Dash, who has just patched in from New York.' in page
    assert '#e8743b' in page
    assert 'Dot:' in page and 'Dash:' in page
    # the invented stories, nothing from a real issue
    assert 'Lumen Robotics jumps 12% in its New York debut' in page
