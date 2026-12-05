"""One briefing issue as e-mail: HTML for the reader, plain text beside it (the operator's briefing, step 2).

The written prose comes from the model; everything around it — the source line, the engine's tag, the link, the
alarm lines of "From the feeds" — comes from the selection, so no figure the engine measured passes through a model
that could round it. Every fixed word is a label of the briefing, so an issue reads in the deployment's language.

The layout is a single sober column (operator, 2026-12-05): a sans-serif system font, no emojis, one accent colour
for the rule under the title and the section names, grey source lines, and colour only where it says something —
a story on the engine's beat that the engine did not flag. Inline styles only: mail clients strip `<style>` blocks
and most of CSS. A text the model wrote in paragraphs keeps them.
"""
import html
import re
from datetime import datetime
from typing import List
from zoneinfo import ZoneInfo

from finiexragengine.core.digest.briefing_selector import episode_line, local_time, short_date, site
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingEpisode,
    BriefingIssue,
    BriefingItem,
    BriefingSelection,
    BriefingText,
    WrittenItem,
)

_ACCENT = '#8b1a1a'
_MISSED = '#a33333'               # the one colour on a source line: on the beat, not flagged
_FONT = "'Segoe UI',Helvetica,Arial,sans-serif"
_SECTION = (f'font-size:13px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:{_ACCENT};'
            'margin:22px 0 10px')
_META = 'margin:0 0 18px;font-size:12px;color:#777'
_WORD = re.compile(r'\w+')


def issue_date(config: BriefingConfig, moment: datetime) -> str:
    """'Tuesday, 1 December' in the briefing's own labels and time zone."""
    local = moment.astimezone(ZoneInfo(config.timezone))
    labels = config.labels
    return labels['date'].format(weekday=labels['weekday_names'].split()[local.weekday()], day=local.day,
                                 month=labels['months'].split()[local.month - 1])


def prose_words(text: BriefingText) -> int:
    """The words the model wrote — what the instruction's budget is about. Source lines, tags and links come on
    top and are not the model's to shorten."""
    parts: List[str] = [text.intro, *text.more, *text.tech_more, *text.week_ahead, *text.today]
    parts += [f'{item.title} {item.text}' for item in [*text.top, *text.tech, *text.feeds]]
    parts += [f'{outcome.date} {outcome.item} {outcome.result}' for outcome in text.outcomes]
    return sum(len(_WORD.findall(part)) for part in parts)


def paragraphs(text: str) -> List[str]:
    """A written text's paragraphs: split at blank lines or line breaks, empty ones dropped."""
    return [part.strip() for part in re.split(r'\n\s*\n|\n', text or '') if part.strip()]


def _number(value: float, config: BriefingConfig) -> str:
    return f'{value:g}'.replace('.', config.labels['decimal'])


def render_issue(selection: BriefingSelection, text: BriefingText, config: BriefingConfig,
                 moment: datetime) -> BriefingIssue:
    labels = config.labels
    escape = html.escape
    subject = f'{config.title} · {issue_date(config, moment)}'

    def link(url: str, label: str) -> str:
        return f'<a href="{escape(url, quote=True)}" style="color:#555">{escape(label)}</a>'

    def meta(chosen: BriefingItem) -> str:
        parts = [escape(chosen.source_name)]
        if chosen.sent_at is not None:
            parts.append(escape(local_time(chosen.sent_at, config)))
        if chosen.tag:
            tag = escape(chosen.tag)
            parts.append(f'<span style="color:{_MISSED}">{tag}</span>' if chosen.state == 'missed' else tag)
        if chosen.link:
            parts.append(f'{escape(labels["also_at"])} {link(chosen.link, chosen.link_site)}')
        return ' · '.join(parts)

    def alarm_meta(episode: BriefingEpisode) -> str:
        parts = [escape(f'{labels["recognised"]} {episode_line(episode, config)}')]
        if episode.trigger_url.startswith('http'):
            parts.append(link(episode.trigger_url, site(episode.trigger_url)))
        return ' · '.join(parts)

    def body_of(written: str, style: str = 'margin:0 0 8px') -> str:
        return ''.join(f'<p style="{style}">{escape(part)}</p>' for part in paragraphs(written))

    def stories(written: List[WrittenItem], metas: List[str], size: int) -> str:
        return ''.join(f'<p style="font-weight:600;font-size:{size}px;margin:0 0 4px">{escape(w.title)}</p>'
                       f'{body_of(w.text)}<p style="{_META}">{m}</p>' for w, m in zip(written, metas))

    def section(label: str, note: str = '') -> str:
        heading = f'<h2 style="{_SECTION}{";margin-bottom:2px" if note else ""}">{escape(label)}</h2>'
        return heading + (f'<p style="margin:0 0 12px;font-size:12px;color:#888">{escape(note)}</p>' if note else '')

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
            f'<li style="margin:0 0 8px">{escape(line)}<br><span style="font-size:12px;color:#777">{meta(c)}</span></li>'
            for line, c in zip(text.more, selection.more)) + '</ul>'
    tech = ''
    if text.tech:
        tech = section(labels['tech']) + stories(text.tech, [meta(c) for c in selection.tech], 16)
    if text.tech_more:
        tech += (f'<p style="margin:0 0 4px;font-size:13px;font-weight:600">{escape(labels["tech_more"])}</p>'
                 '<ul style="margin:0 0 8px;padding-left:18px;font-size:13px">' + ''.join(
                     f'<li>{escape(line)} <span style="color:#888;font-size:11px">· {meta(c)}</span></li>'
                     for line, c in zip(text.tech_more, selection.tech_more)) + '</ul>')
    feeds = ''
    if text.feeds:
        feeds = section(labels['feeds'], labels['feeds_note']) + stories(
            text.feeds, [alarm_meta(e) for e in selection.unconfirmed], 16)
    footer = labels['footer'].format(threshold=_number(config.match_threshold, config))

    body = (f'<div style="max-width:640px;margin:auto;font-family:{_FONT};font-size:15px;line-height:1.5;'
            f'color:#1f1f1f">'
            f'<h1 style="font-size:22px;font-weight:600;margin:0 0 6px">{escape(subject)}</h1>'
            f'<div style="border-top:2px solid {_ACCENT};margin:0 0 14px"></div>'
            + body_of(text.intro, 'margin:0 0 10px;color:#444')
            + section(labels['top']) + stories(text.top, [meta(c) for c in selection.top], 17)
            + more
            + lines(labels['week_ahead'], text.week_ahead)
            + lines(labels['today'], text.today)
            + lines(labels['outcomes'], outcome_lines)
            + tech + feeds
            + f'<p style="margin:22px 0 0;font-size:11px;color:#999">{escape(labels["legend"])}<br>'
              f'{escape(footer)}</p></div>')

    def plain_meta(c: BriefingItem) -> str:
        when = local_time(c.sent_at, config) if c.sent_at is not None else ''
        return '  ' + ' · '.join(part for part in (c.source_name, when, c.tag,
                                                   f'{labels["also_at"]} {c.link}' if c.link else '') if part)

    def plain_story(w: WrittenItem, metaline: str) -> List[str]:
        return [f'- {w.title}'] + [f'  {part}' for part in paragraphs(w.text)] + [metaline]

    plain: List[str] = [subject, ''] + paragraphs(text.intro) + ['', labels['top'].upper()]
    for w, c in zip(text.top, selection.top):
        plain += plain_story(w, plain_meta(c))
    if text.more:
        plain += ['', labels['more'].upper()]
        for line, c in zip(text.more, selection.more):
            plain += [f'- {line}', plain_meta(c)]
    for title, entries in ((labels['week_ahead'], text.week_ahead), (labels['today'], text.today),
                           (labels['outcomes'], outcome_lines)):
        if entries:
            plain += ['', heading(title.upper())] + [f'- {entry}' for entry in entries]
    if text.tech:
        plain += ['', labels['tech'].upper()]
        for w, c in zip(text.tech, selection.tech):
            plain += plain_story(w, plain_meta(c))
    if text.tech_more:
        plain += ['', labels['tech_more'].upper()] + [
            f'- {line}' + (f' · {labels["also_at"]} {c.link}' if c.link else '')
            for line, c in zip(text.tech_more, selection.tech_more)]
    if text.feeds:
        plain += ['', labels['feeds'].upper(), labels['feeds_note']]
        for w, e in zip(text.feeds, selection.unconfirmed):
            plain += plain_story(w, f'  {labels["recognised"]} {episode_line(e, config)}'
                                    + (f' · {e.trigger_url}' if e.trigger_url.startswith('http') else ''))
    plain += ['', labels['legend'], footer]
    return BriefingIssue(subject=subject, html=body, text='\n'.join(plain), words=prose_words(text))
