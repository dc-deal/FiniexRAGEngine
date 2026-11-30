"""One briefing issue as e-mail: HTML for the reader, plain text beside it (the operator's briefing, step 2).

The written prose comes from the model; everything around it — the source line, the engine's tag, the link, the
check section's numbers — comes from the selection, so no figure the engine measured passes through a model that
could round it. Every fixed word is a label of the briefing, so an issue reads in the deployment's language.

The layout is a single column, inline styles only: mail clients strip `<style>` blocks and most of CSS.
"""
import html
import re
from datetime import datetime
from typing import List
from zoneinfo import ZoneInfo

from finiexragengine.core.digest.briefing_selector import episode_line, local_time, short_date, site
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingIssue,
    BriefingItem,
    BriefingSelection,
    BriefingText,
    WrittenItem,
)

_ACCENT = '#b3001b'
# The engine's reaction at a glance: a dot before the source line, the tag in the same colour.
_STATE_DOT = {'episode': '\U0001F7E2', 'cited': '\U0001F7E1', 'missed': '\U0001F534', 'off': '\u26AA'}
_STATE_COLOUR = {'episode': '#1a7f37', 'cited': '#9a6700', 'missed': '#c62828', 'off': '#999999'}
_TRIGGER_CHARS = 110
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
    parts += [f'{item.title} {item.text}' for item in [*text.top, *text.tech]]
    parts += [f'{outcome.date} {outcome.item} {outcome.result}' for outcome in text.outcomes]
    return sum(len(_WORD.findall(part)) for part in parts)


def _number(value: float, config: BriefingConfig) -> str:
    return f'{value:g}'.replace('.', config.labels['decimal'])


def render_issue(selection: BriefingSelection, text: BriefingText, config: BriefingConfig,
                 moment: datetime) -> BriefingIssue:
    labels = config.labels
    escape = html.escape
    subject = f'{config.title} · {issue_date(config, moment)}'

    def link(url: str, label: str) -> str:
        return f'<a href="{escape(url, quote=True)}" style="color:{_ACCENT}">{escape(label)}</a>'

    def meta(chosen: BriefingItem) -> str:
        parts = [f'{_STATE_DOT.get(chosen.state, "")} {escape(chosen.source_name)}'.strip()]
        if chosen.sent_at is not None:
            parts.append(escape(local_time(chosen.sent_at, config)))
        if chosen.tag:
            colour = _STATE_COLOUR.get(chosen.state, '#777')
            parts.append(f'<span style="color:{colour}">{escape(chosen.tag)}</span>')
        if chosen.link:
            parts.append(f'{escape(labels["also_at"])} {link(chosen.link, chosen.link_site)}')
        return ' · '.join(parts)

    def items(written: List[WrittenItem], chosen: List[BriefingItem]) -> str:
        return ''.join(
            f'<p style="margin:0 0 4px"><b>{escape(w.title)}</b></p>'
            f'<p style="margin:0 0 4px">{escape(w.text)}</p>'
            f'<p style="margin:0 0 14px;color:#777;font-size:12px">{meta(c)}</p>'
            for w, c in zip(written, chosen))

    # The week-ahead sections name the issue they come from: '... from Wire Week of Mon 30/11'.
    origin = ''
    if selection.week_ahead_source and selection.week_ahead_sent is not None:
        origin = labels['from_issue'].format(source=selection.week_ahead_source,
                                             date=short_date(selection.week_ahead_sent, config))
    outcome_lines = [f'{o.date} · {o.item} → {o.result}' + (f' ({o.source})' if o.source else '')
                     for o in text.outcomes]

    def heading(label: str) -> str:
        return f'{label} · {origin}' if origin else label

    def more_items() -> str:
        if not text.more:
            return ''
        return (f'<h3>{escape(labels["more"])}</h3><ul>' + ''.join(
            f'<li style="margin:0 0 6px">{escape(line)}<br>'
            f'<span style="color:#777;font-size:12px">{meta(c)}</span></li>'
            for line, c in zip(text.more, selection.more)) + '</ul>')

    def tech_small() -> str:
        # Small print: one line each, the source line on the same line.
        if not text.tech_more:
            return ''
        return (f'<p style="margin:6px 0 2px;font-size:13px"><b>{escape(labels["tech_more"])}</b></p>'
                '<ul style="font-size:13px;margin-top:0">' + ''.join(
                    f'<li>{escape(line)} <span style="color:#777;font-size:11px">· {meta(c)}</span></li>'
                    for line, c in zip(text.tech_more, selection.tech_more)) + '</ul>')

    def lines(title: str, entries: List[str]) -> str:
        if not entries:
            return ''
        return (f'<h3>{escape(heading(title))}</h3><ul>' + ''.join(f'<li>{escape(e)}</li>' for e in entries)
                + '</ul>')

    check_line = labels['check_line'].format(caught=selection.beat_caught, beat=selection.beat_top,
                                             episodes=len(selection.episodes))
    alarms = ''
    for episode in selection.unconfirmed:
        trigger = (f' — {labels["quote_open"]}{escape(episode.trigger_title[:_TRIGGER_CHARS])}'
                   f'{labels["quote_close"]}' if episode.trigger_title else '')
        source = (f' ({link(episode.trigger_url, site(episode.trigger_url))})'
                  if episode.trigger_url.startswith('http') else '')
        alarms += f'<li>{escape(episode_line(episode, config))}{trigger}{source}</li>'
    footer = labels['footer'].format(threshold=_number(config.match_threshold, config))
    # Every episode carried by a newsletter: said so, or the empty list reads like a missing section.
    all_confirmed = (labels['all_confirmed'].format(episodes=len(selection.episodes))
                     if selection.episodes and all(e.confirmed for e in selection.episodes) else '')

    body = (f'<div style="max-width:640px;margin:auto;font-family:Georgia,serif;font-size:15px;color:#222">'
            f'<h2 style="border-bottom:3px solid {_ACCENT};padding-bottom:6px">{escape(subject)}</h2>'
            f'<p><i>{escape(text.intro)}</i></p>'
            f'<h3>{escape(labels["top"])}</h3>{items(text.top, selection.top)}'
            + more_items()
            + lines(labels['week_ahead'], text.week_ahead)
            + lines(labels['today'], text.today)
            + lines(labels['outcomes'], outcome_lines)
            + (f'<h3>{escape(labels["tech"])}</h3>{items(text.tech, selection.tech)}' if text.tech else '')
            + tech_small()
            + f'<h3>{escape(labels["check"])}</h3><p style="font-size:13px">{escape(check_line)}</p>'
            + (f'<p style="font-size:13px">{escape(labels["unconfirmed"])}</p>'
               f'<ul style="font-size:13px">{alarms}</ul>' if alarms else '')
            + (f'<p style="font-size:13px">{escape(all_confirmed)}</p>' if all_confirmed else '')
            + f'<p style="color:#888;font-size:11px">{escape(labels["check_note"])}<br>{escape(labels["legend"])}</p>'
            + f'<p style="color:#999;font-size:11px">{escape(footer)}</p></div>')

    plain: List[str] = [subject, '', text.intro, '', labels['top'].upper()]
    def plain_meta(c: BriefingItem) -> str:
        when = local_time(c.sent_at, config) if c.sent_at is not None else ''
        return '  ' + ' · '.join(part for part in (f'{_STATE_DOT.get(c.state, "")} {c.source_name}'.strip(), when,
                                                   c.tag, f'{labels["also_at"]} {c.link}' if c.link else '') if part)

    for w, c in zip(text.top, selection.top):
        plain += [f'- {w.title}: {w.text}', plain_meta(c)]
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
            plain += [f'- {w.title}: {w.text}'] + ([f'  {labels["also_at"]} {c.link}'] if c.link else [])
    if text.tech_more:
        plain += ['', labels['tech_more'].upper()] + [
            f'- {line}' + (f' · {labels["also_at"]} {c.link}' if c.link else '')
            for line, c in zip(text.tech_more, selection.tech_more)]
    plain += ['', labels['check'].upper(), check_line]
    if all_confirmed:
        plain.append(all_confirmed)
    if selection.unconfirmed:
        plain += [labels['unconfirmed']] + [
            f'- {episode_line(e, config)}' + (f' — {e.trigger_title[:_TRIGGER_CHARS]}' if e.trigger_title else '')
            + (f' ({e.trigger_url})' if e.trigger_url.startswith('http') else '') for e in selection.unconfirmed]
    plain += [labels['check_note'], labels['legend'], '', footer]
    return BriefingIssue(subject=subject, html=body, text='\n'.join(plain), words=prose_words(text))
