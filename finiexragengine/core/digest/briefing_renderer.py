"""One briefing issue as e-mail: HTML for the reader, plain text beside it (the operator's briefing, step 2).

The written prose comes from the model; everything around it — the source line, the engine's tag, the link, the
alarm lines of "From the feeds" — comes from the selection, so no figure the engine measured passes through a model
that could round it. Every fixed word is a label of the briefing, so an issue reads in the deployment's language.

The layout is a single sober column (operator, 2026-12-05): a sans-serif system font, no emojis, one accent colour
for the rule under the title and the section names, grey source lines, and colour only where it says something —
a story on the engine's beat that the engine did not flag. Inline styles only: mail clients strip `<style>` blocks
and most of CSS. A text the model wrote in paragraphs keeps them.

With `markup` on, a written story carries its bold key phrase — marked at its first exact occurrence in the text,
never in a title or the plain text — and, in `image_sections`, its tile: one subject, or two split by a diagonal
(`image_cache.py`), floating right of the title, the text flowing around it (`align="right"` for Outlook's Word engine, `float:right` for every
other client). The tiles travel inside the mail as inline parts (`BriefingIssue.images`, referred to by `cid:`), so
no client blocks them as remote content, and a footer line credits each file.

Written as a persona, the issue opens with the mascot's byline, as a newspaper prints its author's (operator,
2026-12-19): its name, its role, and its round portrait for the issue's emotion, centred on a hairline that runs out
to both sides. The intro follows at the column's full width. When the persona added closing lines, its signature
closes them: the sign-off portrait with the name and the role beside it. Both are tables, never floats — Outlook's
Word engine ignores most floats and every client keeps a table as drawn — and the portraits carry their own white
disc (`mascot.py`), so they look the same on the light and the dark issue.

With a second correspondent, a field-report day opens with both heads side by side, the persona first; the intro
ends with the handover, and her report follows in a block with a thin bar in her colour, its label in the accent.
Every story's source line starts with the name of the one who covers it, semibold, in the line's own colour. The
editorial of two closes every issue the persona wrote, each line led by its speaker's name, and both signatures stand
under it side by side.
"""
import html
import re
import unicodedata
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from finiexragengine.core.digest.briefing_selector import episode_line, local_time, short_date, site
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingEpisode,
    BriefingIssue,
    BriefingItem,
    BriefingSelection,
    BriefingText,
    EditorialLine,
    InlineImage,
    MascotPicture,
    MascotShown,
    ResearchNote,
    StoryImage,
    StoryTile,
    WrittenItem,
    WrittenTopic,
)

_FONT = "'Segoe UI',Helvetica,Arial,sans-serif"
_WORD = re.compile(r'\w+')
# Two palettes. `missed` is the one colour on a source line: a story on the engine's beat it did not flag.
# `divider` is the hairline between two stories of a section.
_LIGHT: Dict[str, str] = {'text': '#1f1f1f', 'intro': '#444444', 'meta': '#777777', 'note': '#888888',
                          'faint': '#999999', 'accent': '#8b1a1a', 'missed': '#a33333', 'link': '#555555',
                          'divider': '#e2e2e2', 'background': '#ffffff'}
_DARK: Dict[str, str] = {'text': '#e8e8e8', 'intro': '#c8c8c8', 'meta': '#a0a0a0', 'note': '#949494',
                         'faint': '#858585', 'accent': '#e08585', 'missed': '#ff8f8f', 'link': '#c8c8c8',
                         'divider': '#3a3a3a', 'background': '#1c1c1c'}
# Element roles. With theme `auto` they carry a class each, and a `prefers-color-scheme: dark` rule recolours them
# where the mail client honours it (Thunderbird, Apple Mail, Outlook); a client that does not keeps the light
# inline colours. Theme `dark` writes the dark palette inline, which every client shows.
_ROLES = ('text', 'intro', 'meta', 'note', 'faint', 'accent', 'missed', 'link')


def _dark_rule() -> str:
    """The `auto` theme's style block, as e-mail dark mode is done today: declare both schemes, recolour every role
    under `prefers-color-scheme: dark` (Apple Mail, Thunderbird, the Outlook apps), and repeat the rules under
    Outlook.com's `[data-ogsc]` / `[data-ogsb]` markers, which it sets when it forces its own dark mode instead of
    answering the media query. A client that honours neither (Gmail) keeps the light inline colours and applies
    its own inversion over them."""
    def rules(prefix: str) -> List[str]:
        found = [f'{prefix}.fx-root{{background:{_DARK["background"]} !important;color:{_DARK["text"]} !important}}']
        found += [f'{prefix}.fx-{role}{{color:{_DARK[role]} !important}}' for role in _ROLES]
        found.append(f'{prefix}.fx-rule{{border-color:{_DARK["accent"]} !important}}')
        found.append(f'{prefix}.fx-divider{{border-color:{_DARK["divider"]} !important}}')
        found.append(f'{prefix}.fx-hairline{{border-color:{_DARK["faint"]} !important}}')
        return found
    return (':root{color-scheme:light dark;supported-color-schemes:light dark}'
            '@media (prefers-color-scheme: dark){' + ''.join(rules('')) + '}'
            + ''.join(rules('[data-ogsc] ')) + ''.join(rules('[data-ogsb] ')))


def issue_date(config: BriefingConfig, moment: datetime) -> str:
    """'Tuesday, 1 December' in the briefing's own labels and time zone."""
    local = moment.astimezone(ZoneInfo(config.timezone))
    labels = config.labels
    return labels['date'].format(weekday=labels['weekday_names'].split()[local.weekday()], day=local.day,
                                 month=labels['months'].split()[local.month - 1])


def prose_words(text: BriefingText) -> int:
    """The words the model wrote — what the instruction's budget is about. Source lines, tags and links come on
    top and are not the model's to shorten."""
    parts: List[str] = [text.intro, text.outro, *text.more, *text.tech_more, *text.week_ahead, *text.today]
    parts += [line.text for line in text.editorial]
    parts += [f'{topic.title} {topic.summary}' for topic in text.topics]
    parts += [line.text for topic in text.topics for line in topic.lines]
    parts += [line.text for line in text.off_record]
    if text.field_report is not None:
        parts.append(text.field_report.text)
    parts += [f'{item.title} {item.text}' for item in [*text.top, *text.tech, *text.feeds]]
    parts += [f'{outcome.date} {outcome.item} {outcome.result}' for outcome in text.outcomes]
    return sum(len(_WORD.findall(part)) for part in parts)


# Markdown emphasis a model adds on its own (`**Washington:**`, 2026-12-19): never shown as asterisks.
_EMPHASIS = re.compile(r'\*\*(.+?)\*\*|__(.+?)__')
_LEAD = re.compile(r'^\*\*(.+?)\*\*\s*')


def unmarked(text: str) -> str:
    """A written text without Markdown emphasis: the words stay, the markers go."""
    return _EMPHASIS.sub(lambda match: match.group(1) or match.group(2), text or '').replace('**', '')


def raw_paragraphs(text: str) -> List[str]:
    """A written text's paragraphs as the model wrote them: split at blank lines or line breaks, empty ones dropped."""
    return [part.strip() for part in re.split(r'\n\s*\n|\n', text or '') if part.strip()]


def paragraphs(text: str) -> List[str]:
    """A written text's paragraphs, without Markdown emphasis."""
    return [unmarked(part) for part in raw_paragraphs(text)]


_BOLD_WORDS = (2, 8)               # a bold phrase outside this many words marks nothing


def bold_once(paragraphs_html: List[str], phrase: str) -> Tuple[List[str], bool]:
    """The escaped paragraphs with the phrase's first exact occurrence in bold, and whether it was found. The
    phrase is escaped the same way as the text, so a quote or an ampersand in it still matches."""
    words = len(phrase.split())
    target = html.escape(phrase.strip())
    if not target or not _BOLD_WORDS[0] <= words <= _BOLD_WORDS[1]:
        return paragraphs_html, False
    for position, part in enumerate(paragraphs_html):
        if target in part:
            marked = part.replace(target, f'<strong style="font-weight:700">{target}</strong>', 1)
            return paragraphs_html[:position] + [marked] + paragraphs_html[position + 1:], True
    return paragraphs_html, False


def credit_name(image: StoryImage) -> str:
    """How a credit names an image: its Commons file title, or — when the title is in a script the issue's reader
    may not read ('日本銀行ロゴ', 2026-12-21) — the subject it shows. The licence follows either way; a file title is
    no part of what an attribution must carry."""
    title = image.commons.rsplit('.', 1)[0]
    readable = all(not char.isalpha() or 'LATIN' in unicodedata.name(char, '') for char in title)
    return title if readable or not image.subject else image.subject


def _number(value: float, config: BriefingConfig) -> str:
    return f'{value:g}'.replace('.', config.labels['decimal'])


def render_issue(selection: BriefingSelection, text: BriefingText, config: BriefingConfig,
                 moment: datetime, images: Optional[Dict[Tuple[str, int], StoryTile]] = None,
                 mascot: Optional[MascotShown] = None) -> BriefingIssue:
    """The issue as HTML and plain text. `images` maps (section, index) to the tile a story shows; `mascot` holds
    the persona's portraits, name and role for its byline and signature."""
    labels = config.labels
    images = images or {}
    shown: Dict[str, StoryTile] = {}            # the tiles used, by file name — each travels once
    bolded = 0
    escape = html.escape
    subject = f'{config.title} · {issue_date(config, moment)}'
    theme = config.theme
    c = _DARK if theme == 'dark' else _LIGHT

    def css(role: str, style: str) -> str:
        """A role's colour inline, and its class for the dark rule."""
        return f'class="fx-{role}" style="' + ';'.join(part for part in (style, f'color:{c[role]}') if part) + '"'

    def link(url: str, label: str) -> str:
        return f'<a href="{escape(url, quote=True)}" {css("link", "")}>{escape(label)}</a>'

    def who(by: str) -> str:
        """The name a mark stands for ('' = no mark, or no second correspondent shown)."""
        if mascot is None or not mascot.co_name or not by:
            return ''
        return mascot.co_name if by == 'co' else mascot.name

    def mark(by: str) -> str:
        """A story's mark at the start of its source line: the name, semibold, in the line's own colour."""
        name = who(by)
        return f'<span style="font-weight:600">{escape(name)}</span> · ' if name else ''

    def meta(chosen: BriefingItem) -> str:
        parts = [escape(chosen.source_name)]
        if chosen.sent_at is not None:
            parts.append(escape(local_time(chosen.sent_at, config)))
        if chosen.tag:
            tag = escape(chosen.tag)
            parts.append(f'<span {css("missed", "")}>{tag}</span>' if chosen.state == 'missed' else tag)
        if chosen.link:
            parts.append(f'{escape(labels["also_at"])} {link(chosen.link, chosen.link_site)}')
        return ' · '.join(parts)

    def alarm_meta(episode: BriefingEpisode) -> str:
        parts = [escape(f'{labels["recognised"]} {episode_line(episode, config)}')]
        if episode.trigger_url.startswith('http'):
            parts.append(link(episode.trigger_url, site(episode.trigger_url)))
        return ' · '.join(parts)

    def phrase_of(part: str) -> str:
        """A block with the first phrase the model marked `**like this**` in bold when it is 2 to 8 words — the one
        thing a skimming reader should catch in a line of the intro's list or in her report, as `bold` is for a
        story. Every other emphasis is dropped, never shown as asterisks."""
        found = _EMPHASIS.search(part)
        phrase = (found.group(1) or found.group(2)) if found is not None else ''
        if not phrase or not _BOLD_WORDS[0] <= len(phrase.split()) <= _BOLD_WORDS[1]:
            return escape(unmarked(part))
        return (escape(unmarked(part[:found.start()])) + f'<strong style="font-weight:700">{escape(phrase)}</strong>'
                + escape(unmarked(part[found.end():])))

    def body_of(written: str, role: str = 'text', style: str = 'margin:0 0 8px', bold: str = '',
                phrases: bool = False) -> str:
        """A written text as paragraphs; a run of lines starting '- ' is a list, like the issue's other lists, and
        a list line's leading `**label**` stays bold — a skimming aid the model meant. With `phrases` (and markup on),
        each paragraph and list line keeps its first marked phrase in bold (`phrase_of`). Any other Markdown
        emphasis is dropped, never shown as asterisks."""
        nonlocal bolded
        marks = phrases and config.markup
        blocks: List[Tuple[str, str]] = []                 # ('p' | 'li', escaped html)
        for part in raw_paragraphs(written):
            if part.startswith('- ') and part[2:].strip():
                entry = part[2:].strip()
                lead = _LEAD.match(entry)
                if lead is None and marks:
                    blocks.append(('li', phrase_of(entry)))
                    continue
                head = (f'<strong style="font-weight:700">{escape(unmarked(lead.group(1)))}</strong> '
                        if lead else '')
                blocks.append(('li', head + escape(unmarked(entry[lead.end():] if lead else entry))))
            else:
                blocks.append(('p', phrase_of(part) if marks else escape(unmarked(part))))
        parts = [html_part for _kind, html_part in blocks]
        if bold and config.markup:
            parts, found = bold_once(parts, bold)
            bolded += found
        rendered: List[str] = []
        for index, ((kind, _before), part) in enumerate(zip(blocks, parts)):
            if kind == 'p':
                rendered.append(f'<p {css(role, style)}>{part}</p>')
                continue
            opens = index == 0 or blocks[index - 1][0] != 'li'
            closes = index == len(blocks) - 1 or blocks[index + 1][0] != 'li'
            rendered.append((f'<ul {css(role, "margin:0 0 10px;padding-left:18px")}>' if opens else '')
                            + f'<li style="margin:0 0 4px">{part}</li>' + ('</ul>' if closes else ''))
        return ''.join(rendered)

    def tile(shows: Optional[StoryTile]) -> str:
        if shows is None:
            return ''
        shown[shows.path.name] = shows
        return (f'<img src="cid:{shows.path.stem}@briefing" width="{shows.width}" height="{shows.height}" '
                f'align="right" alt="{escape(shows.alt, quote=True)}" '
                'style="float:right;margin:4px 0 6px 16px;border:0">')

    def stories(written: List[WrittenItem], metas: List[str], size: int, section_id: str) -> str:
        # A hairline between two stories of a section, so one visibly ends before the next begins; none after the
        # last, where the next section's heading does that.
        divider = f'<div class="fx-divider" style="border-top:1px solid {c["divider"]};margin:0 0 16px"></div>'
        return divider.join(
            tile(images.get((section_id, index)))
            + f'<p {css("text", f"font-weight:600;font-size:{size}px;margin:0 0 4px")}>{escape(unmarked(w.title))}</p>'
            f'{body_of(w.text, bold=w.bold)}<p {css("meta", "margin:0 0 18px;font-size:12px")}>{m}</p>'
            for index, (w, m) in enumerate(zip(written, metas)))

    def portrait(picture: MascotPicture) -> str:
        return (f'<img src="cid:{picture.image.cid}" width="{picture.width}" height="{picture.height}" '
                f'alt="{escape(picture.alt, quote=True)}" style="display:block;border:0">')

    def table(cells: str, style: str, wide: bool = False) -> str:
        return ('<table role="presentation" ' + ('width="100%" ' if wide else '')
                + f'cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;{style}"><tr>'
                + cells + '</tr></table>')

    def two_heads(shown: MascotShown) -> str:
        """A field-report day's byline: both heads side by side, the persona first — each its name and role above
        its portrait — between two hairlines at the portraits' height."""
        def head(name: str, role: str, picture: Optional[MascotPicture]) -> str:
            words = (f'<p {css("text", "margin:0;text-align:center;font-size:16px;font-weight:600")}>'
                     f'{escape(name)}</p>' if name else '')
            words += (f'<p {css("meta", "margin:0 0 8px;text-align:center;font-size:12px;white-space:nowrap")}>'
                      f'{escape(role)}</p>' if role else '')
            image = (f'<img src="cid:{picture.image.cid}" width="{picture.width}" height="{picture.height}" '
                     f'alt="{escape(picture.alt, quote=True)}" style="display:block;border:0;margin:0 auto">'
                     if picture is not None else '')
            return f'<td width="200" valign="top" align="center" style="width:200px;padding:0 4px">{words}{image}</td>'
        drop = (shown.intro.height // 2 if shown.intro is not None else 38)
        line = (f'<td valign="bottom" style="padding:0 10px {drop}px"><div class="fx-hairline" style="border-top:1px '
                f'solid {c["faint"]};font-size:1px;line-height:1px">&nbsp;</div></td>')
        return ('<div style="margin:0 0 14px">' + table(
            line + head(shown.name, shown.role, shown.intro) + head(shown.co_name, shown.co_role, shown.co_report)
            + line, '', wide=True) + '</div>')

    def byline(shown: Optional[MascotShown]) -> str:
        """The persona's byline under the title: its name, its role, and its portrait centred on a hairline that
        runs out to both sides — a three-cell table, the hairlines in the outer cells."""
        if shown is None:
            return ''
        if shown.co_report is not None:
            return two_heads(shown)
        heads = ''
        if shown.name:
            heads += (f'<p {css("text", "margin:0;text-align:center;font-size:16px;font-weight:600")}>'
                      f'{escape(shown.name)}</p>')
        if shown.role:
            heads += f'<p {css("meta", "margin:0;text-align:center;font-size:12px")}>{escape(shown.role)}</p>'
        picture = shown.intro
        if picture is None:
            return f'<div style="margin:0 0 14px">{heads}</div>' if heads else ''
        hairline = (f'<div class="fx-hairline" style="border-top:1px solid {c["faint"]};font-size:1px;'
                    'line-height:1px">&nbsp;</div>')
        return (f'<div style="margin:0 0 14px">{heads}' + table(
            f'<td width="50%" valign="middle" style="padding:0 14px 0 32px">{hairline}</td>'
            f'<td width="{picture.width}" valign="middle" style="width:{picture.width}px">{portrait(picture)}</td>'
            f'<td width="50%" valign="middle" style="padding:0 32px 0 14px">{hairline}</td>',
            f'margin:{"8px" if heads else "0"} 0 0', wide=True) + '</div>')

    def signed(name: str, role: str, picture: Optional[MascotPicture]) -> str:
        """One signature's cells: the sign-off portrait, the name and the role beside it."""
        words = ''
        if name:
            words += f'<p {css("text", "margin:0;font-size:14px;font-weight:600")}>{escape(name)}</p>'
        if role:
            words += f'<p {css("meta", "margin:0;font-size:12px")}>{escape(role)}</p>'
        cells = (f'<td width="{picture.width}" valign="middle" style="width:{picture.width}px;'
                 f'padding:0 12px 0 0">{portrait(picture)}</td>' if picture is not None else '')
        return cells + (f'<td valign="middle">{words}</td>' if words else '')

    def signature(shown: Optional[MascotShown]) -> str:
        """The persona's signature under its outro."""
        if shown is None:
            return ''
        cells = signed(shown.name, shown.role, shown.outro)
        return table(cells, 'margin:6px 0 0') if cells else ''

    def signatures(shown: Optional[MascotShown]) -> str:
        """Both signatures under the editorial, side by side, the persona first — each a table in its own cell."""
        if shown is None:
            return ''
        cells = ''.join(f'<td valign="middle" style="padding:0 24px 0 0">{table(own, "")}</td>'
                        for own in (signed(shown.name, shown.role, shown.outro),
                                    signed(shown.co_name, shown.co_role, shown.co_outro)) if own)
        return table(cells, 'margin:10px 0 0') if cells else ''

    def field_report() -> str:
        """The handover closing the intro, then her report in a block with a thin bar in her colour."""
        report = text.field_report
        if report is None or mascot is None or not mascot.co_name:
            return ''
        bar = mascot.co_colour or c['accent']
        label_style = ('margin:0 0 4px;font-size:12px;font-weight:600;letter-spacing:.06em;'
                       'text-transform:uppercase')
        return (body_of(text.handover, 'intro', 'margin:0 0 14px')
                + table(f'<td width="3" style="width:3px;background:{bar}">&nbsp;</td>'
                        f'<td style="padding:2px 0 2px 14px"><p {css("accent", label_style)}>'
                        f'{escape(text.report_label)}</p>'
                        f'{body_of(report.text, "intro", "margin:0 0 4px", phrases=True)}</td>',
                        'margin:0 0 6px', wide=True))

    def arrived(topic: WrittenTopic) -> List[BriefingItem]:
        """A weekly topic's stories in the order they arrived over the week (one without a time last), whatever
        order the answer listed them in."""
        items = selection.numbered()
        stories = [items[index] for index in topic.stories]
        return sorted(stories, key=lambda story: (story.sent_at is None,
                                                  story.sent_at or datetime.min.replace(tzinfo=timezone.utc)))

    def said(lines: List[EditorialLine]) -> str:
        """A dialogue: each line led by its speaker's name."""
        return ''.join(f'<p {css("intro", "margin:0 0 8px")}><strong {css("text", "font-weight:600")}>'
                       f'{escape(who(line.speaker) or line.speaker)}:</strong> {escape(unmarked(line.text))}</p>'
                       for line in lines)

    def editorial() -> str:
        """The editorial of two after the divider, each line led by its speaker's name, and both signatures."""
        if not text.editorial or mascot is None:
            return ''
        return (f'<div class="fx-divider" style="border-top:1px solid {c["divider"]};margin:22px 0 14px"></div>'
                + said(text.editorial) + signatures(mascot))

    def week() -> str:
        """The weekly edition's topics: each its picture beside the headline (where one was found), the summary of
        what the report was, the dialogue, and under it the stories it covers in the order they arrived — each its
        own headline before its source line, so a reader knows which link is which story — then the later articles
        the dialogue told ('Since then'), a hairline between two topics."""
        divider = f'<div class="fx-divider" style="border-top:1px solid {c["divider"]};margin:0 0 16px"></div>'
        return section(labels['week']) + divider.join(
            tile(images.get(('topics', index)))
            + f'<p {css("text", "font-weight:600;font-size:17px;margin:0 0 6px")}>{escape(unmarked(topic.title))}</p>'
            + (f'<p {css("text", "margin:0 0 10px")}>{escape(unmarked(topic.summary))}</p>' if topic.summary else '')
            + said(topic.lines) + web_note(topic.research)
            + f'<div style="margin:2px 0 18px">' + ''.join(
                f'<p {css("meta", "margin:0 0 3px;font-size:12px")}><span style="font-weight:600">'
                f'{escape(unmarked(story.headline))}</span> · {meta(story)}</p>'
                for story in arrived(topic)) + ''.join(
                f'<p {css("meta", "margin:0 0 3px;font-size:12px")}><span {css("accent", "font-weight:600")}>'
                f'{escape(labels["since_then"])}</span> · <span style="font-weight:600">{escape(unmarked(later.title))}'
                f'</span> · {link(later.url, later.site) if later.url else escape(later.site)} · '
                f'{escape(local_time(later.published_at, config))}</p>'
                for later in topic.since_then) + '</div>'
            for index, topic in enumerate(text.topics))

    def web_note(note: Optional[ResearchNote]) -> str:
        """The second correspondent's web note under a topic's dialogue, set apart by a rule at its side: her label,
        the cited sentences, then the sources by site, linked."""
        if note is None:
            return ''
        name = mascot.co_name if mascot is not None and mascot.co_name else ''
        label = labels['research'].replace('{name}', name).strip()
        sources = ' · '.join(link(source.url, source.site) for source in note.sources)
        return (f'<div class="fx-rule" style="margin:2px 0 12px;padding:2px 0 2px 12px;'
                f'border-left:3px solid {c["accent"]}">'
                f'<p {css("meta", "margin:0 0 4px;font-size:12px;font-weight:600")}>{escape(label)}</p>'
                f'<p {css("text", "margin:0 0 4px")}>{escape(" ".join(note.sentences))}</p>'
                f'<p {css("meta", "margin:0;font-size:12px")}>{sources}</p></div>')

    def is_new(story: BriefingItem) -> bool:
        """A weekly story that came after the daily's last issue — new to the reader."""
        return bool(text.late_since and story.sent_at and story.sent_at >= text.late_since)

    def also() -> str:
        """The week's stories no topic took, as the daily lists its further stories: the headline, under it the
        source line — a new one marked so — in the order they arrived."""
        if not text.also:
            return ''
        items = selection.numbered()
        new = f'<span {css("accent", "font-weight:600")}>{escape(labels["new"])}</span> · '
        return section(labels['more']) + '<ul style="margin:0 0 8px;padding-left:18px">' + ''.join(
            f'<li style="margin:0 0 8px">{escape(unmarked(items[index].headline))}<br>'
            f'<span {css("meta", "font-size:12px")}>{new if is_new(items[index]) else ""}{meta(items[index])}</span></li>'
            for index in text.also) + '</ul>'

    def off_record() -> str:
        """The closing segment under its topic, then both signatures — or, without one, the signatures alone."""
        if mascot is None:
            return ''
        if not text.off_record:
            return (f'<div class="fx-divider" style="border-top:1px solid {c["divider"]};margin:22px 0 14px"></div>'
                    + signatures(mascot))
        label = labels['off_record'] + (f' · {text.off_record_topic}' if text.off_record_topic else '')
        # The two together under the heading, then their exchange: on a phone a picture beside the lines would
        # squeeze them into a narrow column.
        pair = (f'<div style="margin:0 0 12px">{portrait(mascot.pair)}</div>' if mascot.pair is not None else '')
        return section(label) + pair + said(text.off_record) + signatures(mascot)

    def section(label: str, note: str = '') -> str:
        style = ('font-size:13px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;'
                 f'margin:22px 0 {"2px" if note else "10px"}')
        heading = f'<h2 {css("accent", style)}>{escape(label)}</h2>'
        return heading + (f'<p {css("note", "margin:0 0 12px;font-size:12px")}>{escape(note)}</p>' if note else '')

    # The week-ahead sections name the issue they come from: '... from Wire Week of Mon 30/11'.
    origin = ''
    if selection.week_ahead_source and selection.week_ahead_sent is not None:
        origin = labels['from_issue'].format(source=selection.week_ahead_source,
                                             date=short_date(selection.week_ahead_sent, config))
    outcome_lines = [f'{o.date} · {o.item} → {o.result}' + (f' ({o.source})' if o.source else '')
                     for o in text.outcomes]

    def heading(label: str) -> str:
        return f'{label} · {origin}' if origin else label

    def lines(title: str, entries: List[str]) -> str:
        if not entries:
            return ''
        return (section(heading(title)) + '<ul style="margin:0 0 8px;padding-left:18px">'
                + ''.join(f'<li style="margin:0 0 4px">{escape(e)}</li>' for e in entries) + '</ul>')

    more = ''
    if text.more:
        more = section(labels['more']) + '<ul style="margin:0 0 8px;padding-left:18px">' + ''.join(
            f'<li style="margin:0 0 8px">{escape(unmarked(line))}<br><span {css("meta", "font-size:12px")}>{meta(item)}</span></li>'
            for line, item in zip(text.more, selection.more)) + '</ul>'
    tech = ''
    if text.tech:
        tech = section(labels['tech']) + stories(text.tech, [mark(w.by) + meta(item)
                                                             for w, item in zip(text.tech, selection.tech)], 16,
                                                 'tech')
    if text.tech_more:
        tech += (f'<p {css("text", "margin:0 0 4px;font-size:13px;font-weight:600")}>{escape(labels["tech_more"])}</p>'
                 '<ul style="margin:0 0 8px;padding-left:18px;font-size:13px">' + ''.join(
                     f'<li>{escape(unmarked(line))} <span {css("note", "font-size:11px")}>· {meta(item)}</span></li>'
                     for line, item in zip(text.tech_more, selection.tech_more)) + '</ul>')
    feeds = ''
    if text.feeds:
        feeds = section(labels['feeds'], labels['feeds_note']) + stories(
            text.feeds, [mark(w.by) + alarm_meta(e) for w, e in zip(text.feeds, selection.unconfirmed)], 16, 'feeds')
    outro = ''
    if text.outro.strip():
        outro = (f'<div class="fx-divider" style="border-top:1px solid {c["divider"]};margin:22px 0 14px"></div>'
                 + body_of(text.outro, 'intro', 'margin:0 0 8px') + signature(mascot))
    outro += editorial()
    footer = labels['footer'].format(threshold=_number(config.match_threshold, config))
    top = section(labels['top']) + stories(text.top, [mark(w.by) + meta(item)
                                                      for w, item in zip(text.top, selection.top)], 17, 'top')
    # Every story is built by now, so `shown` holds every tile used. Each file once, with its licence; a portrait
    # with its author, whom its licence asks to be named.
    credited: Dict[str, StoryImage] = {}
    for shows in shown.values():
        for image in shows.images:
            credited.setdefault(image.commons, image)
    credits = '; '.join(f'{credit_name(image)} ({image.licence or "licence not stated"}'
                        + (f', {image.artist}' if image.kind == 'person' and image.artist else '') + ')'
                        for image in credited.values())
    credit_line = (f'<p {css("faint", "margin:6px 0 0;font-size:11px")}>'
                   f'{escape(labels["image_credits"].format(credits=credits))}</p>') if credits else ''

    # Every theme writes its background into the mail: a client's own recolouring is then predictable, and a dark
    # issue is dark in every client.
    root = (f'<div class="fx-root" style="max-width:640px;margin:auto;font-family:{_FONT};font-size:15px;'
            f'line-height:1.5;color:{c["text"]};background:{c["background"]};padding:20px 22px">'
            f'<h1 {css("text", "font-size:22px;font-weight:600;margin:0 0 6px")}>{escape(subject)}</h1>'
            f'<div class="fx-rule" style="border-top:2px solid {c["accent"]};margin:0 0 14px"></div>'
            + byline(mascot)
            + body_of(text.intro, 'intro', 'margin:0 0 10px', phrases=True)
            + (week() + also() + off_record() if text.topics else
               field_report()
               + top
               + more
               + lines(labels['week_ahead'], text.week_ahead)
               + lines(labels['today'], text.today)
               + lines(labels['outcomes'], outcome_lines)
               + tech + feeds + outro)
            + f'<p {css("faint", "margin:22px 0 0;font-size:11px")}>{escape(labels["legend"])}<br>'
              f'{escape(footer)}</p>{credit_line}</div>')
    # A whole document: the colour-scheme declaration and the dark rule need a head. `auto` declares both
    # schemes and recolours in dark mode; `light` and `dark` declare their one scheme.
    scheme = {'auto': 'light dark', 'light': 'light', 'dark': 'dark'}[theme]
    style = f'<style>{_dark_rule()}</style>' if theme == 'auto' else ''
    body = (f'<!doctype html><html><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta name="color-scheme" content="{scheme}"><meta name="supported-color-schemes" content="{scheme}">'
            f'{style}</head><body class="fx-root" style="margin:0;padding:12px 0;background:{c["background"]}">'
            f'{root}</body></html>')

    def plain_meta(c: BriefingItem, by: str = '', headline: str = '') -> str:
        when = local_time(c.sent_at, config) if c.sent_at is not None else ''
        return '  ' + ' · '.join(part for part in (headline, who(by), c.source_name, when, c.tag,
                                                   f'{labels["also_at"]} {c.link}' if c.link else '') if part)

    def plain_story(w: WrittenItem, metaline: str) -> List[str]:
        return [f'- {unmarked(w.title)}'] + [f'  {part}' for part in paragraphs(w.text)] + [metaline]

    # The byline and the signature in one line each: 'Pip, AI correspondent'; with the second correspondent beside
    # it on a field-report day, and under the editorial: 'Pip, AI correspondent · Pipette, AI foreign correspondent'.
    lead_line = ', '.join(part for part in (mascot.name, mascot.role) if part) if mascot is not None else ''
    co_line = ', '.join(part for part in (mascot.co_name, mascot.co_role) if part) if mascot is not None else ''
    both = text.field_report is not None or bool(text.topics)
    heads = ' · '.join(part for part in (lead_line, co_line if both else '') if part)
    plain: List[str] = ([subject, ''] + ([heads, ''] if heads else []) + paragraphs(text.intro))
    if text.topics:
        # The weekly edition: its topics with their dialogue and source lines, the closing segment, both names.
        plain += ['', labels['week'].upper()]
        for topic in text.topics:
            plain += [f'- {unmarked(topic.title)}'] + ([f'  {unmarked(topic.summary)}'] if topic.summary else [])
            plain += [f'  {who(line.speaker) or line.speaker}: {unmarked(line.text)}' for line in topic.lines]
            if topic.research is not None:
                name = mascot.co_name if mascot is not None and mascot.co_name else ''
                plain += [f'  {labels["research"].replace("{name}", name).strip()}: {" ".join(topic.research.sentences)}',
                          '  ' + ' · '.join(source.url for source in topic.research.sources)]
            plain += [plain_meta(story, headline=unmarked(story.headline)) for story in arrived(topic)]
            plain += ['  ' + ' · '.join(part for part in (labels['since_then'], unmarked(later.title), later.site,
                                                          local_time(later.published_at, config), later.url) if part)
                      for later in topic.since_then]
        if text.also:
            plain += ['', labels['more'].upper()]
            for index in text.also:
                story = selection.numbered()[index]
                plain += [f'- {unmarked(story.headline)}',
                          plain_meta(story, headline=labels['new'] if is_new(story) else '')]
        if text.off_record:
            label = labels['off_record'] + (f' · {text.off_record_topic}' if text.off_record_topic else '')
            plain += ['', label.upper()]
            plain += [f'{who(line.speaker) or line.speaker}: {unmarked(line.text)}' for line in text.off_record]
        if mascot is not None:
            plain.append('— ' + ' · '.join(part for part in (lead_line, co_line) if part))
    else:
        if text.field_report is not None and mascot is not None and mascot.co_name:
            plain += ['', *paragraphs(text.handover), '',
                      f'— {text.report_label}: ' + ' '.join(paragraphs(text.field_report.text))]
        plain += ['', labels['top'].upper()]
        for w, c in zip(text.top, selection.top):
            plain += plain_story(w, plain_meta(c, w.by))
        if text.more:
            plain += ['', labels['more'].upper()]
            for line, c in zip(text.more, selection.more):
                plain += [f'- {unmarked(line)}', plain_meta(c)]
        for title, entries in ((labels['week_ahead'], text.week_ahead), (labels['today'], text.today),
                               (labels['outcomes'], outcome_lines)):
            if entries:
                plain += ['', heading(title.upper())] + [f'- {entry}' for entry in entries]
        if text.tech:
            plain += ['', labels['tech'].upper()]
            for w, c in zip(text.tech, selection.tech):
                plain += plain_story(w, plain_meta(c, w.by))
        if text.tech_more:
            plain += ['', labels['tech_more'].upper()] + [
                f'- {line}' + (f' · {labels["also_at"]} {c.link}' if c.link else '')
                for line, c in zip(text.tech_more, selection.tech_more)]
        if text.feeds:
            plain += ['', labels['feeds'].upper(), labels['feeds_note']]
            for w, e in zip(text.feeds, selection.unconfirmed):
                plain += plain_story(w, '  ' + (f'{who(w.by)} · ' if who(w.by) else '')
                                        + f'{labels["recognised"]} {episode_line(e, config)}'
                                        + (f' · {e.trigger_url}' if e.trigger_url.startswith('http') else ''))
        if text.outro.strip():
            plain += [''] + paragraphs(text.outro) + ([f'— {lead_line}'] if lead_line else [])
        if text.editorial and mascot is not None:
            plain += [''] + [f'{who(line.speaker) or line.speaker}: {unmarked(line.text)}' for line in text.editorial]
            plain.append('— ' + ' · '.join(part for part in (lead_line, co_line) if part))
    plain += ['', labels['legend'], footer] + ([labels['image_credits'].format(credits=credits)] if credits else [])
    inline = [InlineImage(cid=f'{shows.path.stem}@briefing', data=shows.path.read_bytes()) for shows in shown.values()]
    if mascot is not None:
        # Each picture once, though the intro and the outro may show the same one.
        pictures = {picture.image.cid: picture.image
                    for picture in (mascot.intro, mascot.outro, mascot.co_report, mascot.co_outro, mascot.pair)
                    if picture is not None}
        inline += list(pictures.values())
    marked = len(text.top) + len(text.tech) + len(text.feeds) if config.markup else 0
    return BriefingIssue(subject=subject, html=body, text='\n'.join(plain), words=prose_words(text), images=inline,
                         bold=bolded, marked=marked)
