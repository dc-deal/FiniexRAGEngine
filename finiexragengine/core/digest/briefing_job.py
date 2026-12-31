"""One briefing run — select, write, render, send — and its census (the operator's briefing, step 2).

A run covers the window from the briefing's previous scheduled slot to now, so Monday's issue holds the weekend
when Sunday has no slot. It reads:

- the newsletter stories of the window, matched against the fast feeds and the engine's citations
  (`story_matcher.py`), and chosen by rule (`briefing_selector.py`);
- every breaking episode that opened in the window, for the check section;
- the newest week-ahead issue of the last seven days — its dated items, and for each the stories of the window
  that followed it (a story at or above `follow_up_threshold`), with the newsletter and the day that reported it.
  Its preview is printed only in the first issue after it arrived, and in that issue nothing is looked for as a
  follow-up: the same day's newsletters preview its items, and a preview is not an outcome. Later issues show the
  day's items and what came of the past ones.

Then one paid call writes the prose, the renderer builds the mail, and the sender delivers it. **An issue always
goes out**: a story the answer left out is shown with its own headline and facts, an answer over the word limit
twice is sent in its shorter version, a call that fails twice leaves an issue of headlines and facts, and a window
without a newsletter story sends what it has with a line saying so — the census notes each of these. The rendered issue
and its selection (why each story is in it) are kept under `<output_dir>/<briefing_id>/` whether or not it went
out, and the issue date of the last send is recorded there: a restart inside the slot, or a second run the same day, does not send it twice.
The kept selections are also the briefing's memory: a story an issue of the last `repeat_days` days showed is not
shown again. On a day off (`skip_dates`) nothing goes out, and the next issue covers that day too.

Written as a persona (`persona`), the answer names the issue's emotion and may add closing lines; the mascot's
picture for that emotion stands beside the intro and its sign-off picture beside the outro (`mascot.py`).

With a second correspondent (`persona.co`) the code decides what the model only proposes. Before the call it counts
this week's field reports and scenes (Monday to Sunday in the briefing's zone) from the kept scheduled issues — the
files the repeat memory reads, so a test send at another hour never counts — and tells the instruction whether each
is open. After it, a report or a scene given while closed is dropped, a report about a story the issue does not
hold is dropped, a scene without a fitting picture is dropped, every story without a known mark is the persona's
and the report's story is always hers; the handover and the report's label are filled from their templates. The
kept selection records what was shown (`co`), which is what the next count reads.

The run never raises into the scheduler on a writing or sending failure — the result says what happened, and a
census line is logged either way.
"""
import base64
import json
import logging
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

import httpx

from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.core.digest.briefing_renderer import issue_date, render_issue
from finiexragengine.core.digest.briefing_selector import (
    collect_episodes,
    is_day_off,
    mark_confirmed,
    previous_slot,
    select_sections,
    short_date,
)
from finiexragengine.core.digest.briefing_writer import BriefingWriter, clip_sentences, complete_text, complete_weekly
from finiexragengine.core.digest.image_cache import ImageCache
from finiexragengine.core.digest.mail_sender import MailDelivery, MailSender, resolve_account
from finiexragengine.core.digest.mascot import INTRO_MOMENTS, WEEKEND, Mascot, cast_problems
from finiexragengine.core.digest.since_then import since_then_candidates
from finiexragengine.core.digest.story_images import StoryImages, person_in_headline
from finiexragengine.core.digest.weekly_research import WeeklyResearch
from finiexragengine.core.digest.story_matcher import (
    StoryMatcher,
    envelope_rows,
    latest_versions,
    mail_message_id,
    split_sources,
)
from finiexragengine.core.llm.openai_research_provider import OpenAIResearchProvider
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.core.llm.provider_factory import build_provider
from finiexragengine.core.mail.mail_store import MailStore
from finiexragengine.core.observability.budget_guard import BudgetGuard
from finiexragengine.core.observability.cost_recorder import CostRecorder
from finiexragengine.core.observability.stage_timer import StageTimer
from finiexragengine.core.rag.pgvector_store import PgVectorStore
from finiexragengine.exceptions.ragengine_errors import BudgetExceededError, ConfigurationError, LLMError
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingIssue,
    BriefingItem,
    BriefingRunResult,
    BriefingSelection,
    BriefingText,
    CoCensus,
    CoWindow,
    FollowUp,
    MascotShown,
    StoryTile,
    WeekAheadItem,
    WeeklyCensus,
    SinceThenCandidate,
    WeeklyWindow,
    WrittenBriefing,
    WrittenItem,
)

logger = logging.getLogger(__name__)

# How far back the current week-ahead issue is looked for: one a week arrives, so a week covers it.
_WEEK_AHEAD_LOOKBACK = timedelta(days=7)
# A story's articles carry the mail's sending time; read a little either side and keep the one mail by its id.
_SAME_MAIL_SLACK = timedelta(hours=1)
# The nearest stories of the window looked at per week-ahead item, and how much of each follow-up the writer reads.
_FOLLOW_UP_TOP_K = 3
_FOLLOW_UP_CHARS = 200
# Writing attempts: an answer that runs over the refusal limit or misses an item is written once more.
_WRITE_ATTEMPTS = 2
# The earlier scheduled issues whose editorial and report lines the instruction reads, so a turn of phrase does not
# become a formula ('In Washington, I'd keep the distinction…' on two days running, 2026-12-21/22).
_RECENT_ISSUES = 3
_RECENT_DAYS = 7                  # how far back they are looked for: a week covers a weekend and a day off
# How far back the weekly edition looks for the last one's personal topic: past a skipped Saturday or two.
_LOOKBACK_EDITIONS = 28

EnvelopeReader = Callable[[str, datetime, datetime], Iterator[Tuple[str, Any]]]


class BriefingState:
    """The issue date of the last send, in `<dir>/state.json` — one small file, written whole."""

    def __init__(self, directory: Path) -> None:
        self._path = directory / 'state.json'

    def last_issue(self) -> Optional[str]:
        try:
            return json.loads(self._path.read_text(encoding='utf-8')).get('last_issue')
        except (OSError, ValueError):
            return None

    def record(self, issue: str, sent_at: datetime) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'last_issue': issue, 'sent_at': sent_at.isoformat()}), encoding='utf-8')
        temporary.replace(self._path)


class BriefingJob:
    """Composes and sends one briefing's issue."""

    def __init__(self, config: BriefingConfig, *, database_url: str, store: PgVectorStore,
                 mail_store: MailStore, feed_source_ids: Sequence[str], writer: BriefingWriter,
                 sender: Optional[MailDelivery], envelope_reader: EnvelopeReader = envelope_rows,
                 images: Optional[StoryImages] = None, mascot: Optional[Mascot] = None,
                 co_mascot: Optional[Mascot] = None, daily: Optional[BriefingConfig] = None,
                 research: Optional[WeeklyResearch] = None) -> None:
        self._config = config
        self._database_url = database_url
        self._store = store
        self._mail = mail_store
        self._feeds = list(feed_source_ids)
        self._writer = writer
        self._sender = sender
        self._envelopes = envelope_reader
        self._images = images                   # the image resolver, with `markup` on
        self._mascot = mascot                   # the persona's pictures, with `persona` on
        self._co_mascot = co_mascot             # the second correspondent's, with `persona.co` on
        self._daily = daily                     # the daily a weekly edition follows (`weekly.daily_briefing`)
        self._research = research               # the weekly edition's web note, with `weekly.research` on
        self._directory = Path(config.output_dir) / config.briefing_id
        self._state = BriefingState(self._directory)

    @property
    def config(self) -> BriefingConfig:
        return self._config

    @property
    def sender(self) -> Optional[MailDelivery]:
        return self._sender

    # ── selection ────────────────────────────────────────────────────────────

    def select(self, now: datetime, timer: Optional[StageTimer] = None) -> BriefingSelection:
        """Everything the issue holds, chosen by rule — no spend."""
        config = self._config
        timer = timer or StageTimer()
        since, until = previous_slot(config, now), now
        logger.info('[BRIEFING] %s · window %s → %s · matching the newsletter stories', config.briefing_id,
                    since.isoformat(timespec='minutes'), until.isoformat(timespec='minutes'))
        matcher = StoryMatcher(self._database_url, self._store, self._mail)
        matches = timer.time('match', lambda: matcher.match(
            [config.mail_source], self._feeds, since, until, threshold=config.match_threshold,
            top_k=config.match_top_k, hours=config.match_hours))
        # The stories' own embeddings: two tellings of one story are merged when they are alike.
        embeddings = {item.article.article_id: item.embedding for item in latest_versions(
            self._store.articles_between([config.mail_source], since, until))}
        # One grouping for every section: a story is shown once, top before tech — and not again after a recent
        # issue showed it.
        sections = select_sections(matches, config, embeddings, self._shown_before(since))
        logger.info('[BRIEFING] %s · %d stories matched · reading the episodes', config.briefing_id, len(matches))
        episodes = timer.time('episodes', lambda: collect_episodes(
            self._envelopes(self._database_url, since, until), config.pipelines, since, until))
        mark_confirmed(episodes, matches)
        unconfirmed = [episode for episode in episodes if not episode.confirmed]
        unconfirmed = unconfirmed[-config.check_episodes:] if config.check_episodes else []
        # 'From the feeds' tells each unconfirmed alarm by the article that set it off: its summary, one read.
        triggers = self._store.summaries([e.trigger_article_id for e in unconfirmed if e.trigger_article_id])
        for episode in unconfirmed:
            title, summary = triggers.get(episode.trigger_article_id, ('', ''))
            episode.trigger_summary = summary
            episode.trigger_title = episode.trigger_title or title
        selection = BriefingSelection(
            since=since, until=until, stories=len(matches), top=sections.top, more=sections.more,
            tech=sections.tech, tech_more=sections.tech_more,
            episodes=episodes, unconfirmed=unconfirmed,
            beat_top=sections.beat_top, beat_caught=sections.beat_caught, repeats=sections.repeats)
        timer.time('week_ahead', lambda: self._week_ahead(selection))
        return selection

    def _week_ahead(self, selection: BriefingSelection) -> None:
        """The newest week-ahead issue's items into the selection, with its newsletter and sending time. While the
        issue is fresh (it arrived inside the window) no follow-up is looked for: the same day's newsletters preview
        its items, and a preview is not an outcome. Later, each item gets the window's stories that followed it,
        each labelled with its newsletter and day."""
        config = self._config
        since, until = selection.since, selection.until
        names = {entry.sender.lower(): entry.name for entry in config.senders}
        senders = [entry.sender for entry in config.senders if entry.section == 'week_ahead']
        if not senders or not config.week_ahead_items or not config.mail_source:
            return
        newest = self._mail.newest_mail(senders, until - _WEEK_AHEAD_LOOKBACK, until)
        if newest is None:
            return
        source_id, message_id, sent_at, sender = newest
        selection.week_ahead_source = names.get(sender.lower(), sender)
        selection.week_ahead_sent = sent_at
        selection.week_ahead_fresh = since <= sent_at < until
        stored = self._store.articles_between([source_id], sent_at - _SAME_MAIL_SLACK, sent_at + _SAME_MAIL_SLACK)
        items = [item for item in latest_versions(stored) if mail_message_id(item.article.url) == message_id]
        items.sort(key=lambda item: int(item.article.url.rpartition('#')[2] or 0))
        index = {} if selection.week_ahead_fresh else self._mail.message_index(since, until)
        for item in items[:config.week_ahead_items]:
            follow_ups: List[FollowUp] = []
            if not selection.week_ahead_fresh:
                hits = self._store.query(item.embedding, _FOLLOW_UP_TOP_K, since=since, until=until,
                                         only_source_ids=[config.mail_source])
                for hit in hits:
                    hit_message = mail_message_id(hit.article.url)
                    if (1.0 - hit.distance) < config.follow_up_threshold or hit_message == message_id:
                        continue
                    hit_sender = index.get(hit_message or '', ('', ''))[0]
                    text = f'{hit.article.title}: {clip_sentences(hit.article.summary, _FOLLOW_UP_CHARS)}'
                    if any(existing.text == text for existing in follow_ups):
                        continue
                    follow_ups.append(FollowUp(
                        text=text, source=f'{names.get(hit_sender.lower(), hit_sender or "?")} · '
                                          f'{short_date(hit.article.published_at, config)}'))
            selection.week_ahead.append(WeekAheadItem(headline=item.article.title, facts=item.article.summary,
                                                      follow_ups=follow_ups))

    def _shown_before(self, since: datetime) -> List[List[float]]:
        """The embeddings of the stories the issues of the last `repeat_days` days showed. Read from their kept
        selections — scheduled issues only, a test send at another hour is not an issue the reader had — and matched
        to the stored stories by article id, or by headline for a selection kept before it carried the ids."""
        config = self._config
        if config.repeat_days <= 0 or self._store is None:
            return []
        local = since.astimezone(ZoneInfo(config.timezone))
        ids: List[str] = []
        headlines: List[str] = []
        for back in range(0, config.repeat_days):
            day = (local - timedelta(days=back)).date()
            path = self._directory / f'issue_{day:%Y-%m-%d}_{config.hour:02d}{config.minute:02d}.json'
            try:
                record = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            for section in ('top', 'more', 'tech', 'tech_more'):
                for entry in record.get(section) or []:
                    if entry.get('article_id'):
                        ids.append(entry['article_id'])
                    elif entry.get('headline'):
                        headlines.append(entry['headline'])
        if not ids and not headlines:
            return []
        # The stories those issues showed arrived within their windows — the oldest one may have spanned a weekend
        # and a day off, hence the margin.
        return self._store.embeddings_of([config.mail_source], since - timedelta(days=config.repeat_days + 4),
                                         since, ids, headlines)

    # ── the second correspondent ─────────────────────────────────────────────

    @property
    def _co_on(self) -> bool:
        return self._config.persona.co.enabled and self._co_mascot is not None and self._mascot is not None

    def _co_week(self, local: datetime) -> Tuple[int, int]:
        """This week's field reports and scenes (Monday to Sunday in the briefing's zone), from the kept selections
        of the scheduled issues — a test send at another hour is not an issue the reader had, a report the CLI forced
        open does not count, and the file this run is about to write is not read."""
        config = self._config
        this_run = f'issue_{local:%Y-%m-%d_%H%M}.json'
        monday = local.date() - timedelta(days=local.weekday())
        reports = scenes = 0
        for offset in range(local.weekday() + 1):
            name = f'issue_{monday + timedelta(days=offset):%Y-%m-%d}_{config.hour:02d}{config.minute:02d}.json'
            if name == this_run:
                continue
            try:
                kept = (json.loads((self._directory / name).read_text(encoding='utf-8')) or {}).get('co') or {}
            except (OSError, ValueError, AttributeError):
                continue
            reports += bool(kept.get('report')) and not kept.get('forced')
            scenes += bool(kept.get('scene'))
        return reports, scenes

    def _earlier_issues(self, local: datetime, days: int) -> List[Dict[str, Any]]:
        """The kept records of the scheduled issues before this run, newest first, from the last `days` days (today
        included — a test send at another hour reads the morning's issue). The file this run is about to write is not
        read, and a test send's own file never is: only the scheduled hour's files are issues the reader had."""
        config = self._config
        this_run = f'issue_{local:%Y-%m-%d_%H%M}.json'
        found: List[Dict[str, Any]] = []
        for back in range(days + 1):
            day = (local - timedelta(days=back)).date()
            name = f'issue_{day:%Y-%m-%d}_{config.hour:02d}{config.minute:02d}.json'
            if name == this_run:
                continue
            try:
                record = json.loads((self._directory / name).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict):
                found.append(record)
        return found

    def _recent_lines(self, local: datetime) -> List[Dict[str, str]]:
        """The editorial lines and field reports of the last `_RECENT_ISSUES` scheduled issues, newest first — what
        the instruction must not echo. A record kept before it carried its written lines lends nothing."""
        lines: List[Dict[str, str]] = []
        for record in self._earlier_issues(local, _RECENT_DAYS)[:_RECENT_ISSUES]:
            written = record.get('written') or {}
            if written.get('report'):
                lines.append({'kind': 'report', 'speaker': 'co', 'text': written['report']})
            for line in written.get('editorial') or []:
                if line.get('text'):
                    lines.append({'kind': 'editorial', 'speaker': line.get('speaker') or 'lead',
                                  'text': line['text']})
        return lines

    def _report_last_issue(self, local: datetime) -> bool:
        """Whether the week's previous scheduled issue had a field report (a forced one does not count)."""
        earlier = self._earlier_issues(local, local.weekday())
        if not earlier:
            return False
        kept = earlier[0].get('co') or {}
        return bool(kept.get('report')) and not kept.get('forced')

    def _co_window(self, local: datetime, forced: bool, census: CoCensus) -> CoWindow:
        """What the second correspondent may do today, counted before the call — and the lines both wrote lately."""
        persona = self._config.persona
        reports, scenes = self._co_week(local)
        census.reports_week, census.reports_cap, census.forced = reports, persona.co.field_reports_per_week, forced
        open_by_count = reports < persona.co.field_reports_per_week
        apart = persona.co.field_reports_apart and open_by_count and self._report_last_issue(local)
        census.apart = apart and not forced
        return CoWindow(report=forced or (open_by_count and not apart),
                        scenes=dict(persona.scenes) if scenes < persona.scenes_per_week else {},
                        recent=self._recent_lines(local))

    def _settle(self, text: BriefingText, window: Optional[CoWindow]) -> Tuple[BriefingText, List[str]]:
        """The answer's second-correspondent fields as the code allows them, and what was dropped: a report or a
        scene given while closed, a report on a story the issue does not hold or without a place or a text, a scene
        without a fitting picture. Every story's mark is 'lead' or 'co' (unknown = the lead's; the report's story is
        always hers), cleared with `story_marks` off. A text the persona did not write (no emotion) keeps nothing."""
        if window is None or not self._co_on:
            return text, []
        persona = self._config.persona
        co = persona.co
        blank = {'field_report': None, 'handover': '', 'report_label': '', 'editorial': [], 'scene': ''}
        if not text.mood:
            return text.model_copy(update={**blank, 'top': [w.model_copy(update={'by': ''}) for w in text.top],
                                           'tech': [w.model_copy(update={'by': ''}) for w in text.tech],
                                           'feeds': [w.model_copy(update={'by': ''}) for w in text.feeds]}), []
        dropped: List[str] = []
        sections = {'top': text.top, 'tech': text.tech, 'feeds': text.feeds}
        report = text.field_report
        if report is not None:
            if not window.report:
                dropped.append('report (closed)')
                report = None
            elif not 0 <= report.index < len(sections[report.section]):
                dropped.append(f'report (no {report.section} story {report.index})')
                report = None
            elif not report.text.strip() or not report.place.strip():
                dropped.append('report (no place or no text)')
                report = None
        scene = text.scene.strip()
        if scene and scene not in window.scenes:
            dropped.append(f'scene {scene} ({"closed" if scene in persona.scenes else "unknown"})')
            scene = ''
        elif scene and self._mascot.scene(scene, text.mood) is None:
            dropped.append(f'scene {scene} (no fitting picture for {text.mood})')
            scene = ''

        def marked(section: str) -> List[WrittenItem]:
            items = []
            for index, written in enumerate(sections[section]):
                by = written.by if written.by in ('lead', 'co') else 'lead'
                if report is not None and (report.section, report.index) == (section, index):
                    by = 'co'
                items.append(written.model_copy(update={'by': by if co.story_marks else ''}))
            return items

        name = co.name or self._co_mascot.name
        place = ' '.join(report.place.split()) if report is not None else ''
        return text.model_copy(update={
            'field_report': report.model_copy(update={'place': place}) if report is not None else None,
            'handover': co.handover.format(name=name, place=place) if report is not None else '',
            'report_label': co.report_label.format(name=name, place=place) if report is not None else '',
            'editorial': [line for line in text.editorial if line.text.strip()], 'scene': scene,
            'top': marked('top'), 'tech': marked('tech'), 'feeds': marked('feeds')}), dropped

    # ── the weekly edition ───────────────────────────────────────────────────

    def _personal_topic(self, local: datetime) -> Tuple[str, str]:
        """The closing segment's topic and hint: the next in the list after the one the last scheduled edition used
        — read from its kept record — so none repeats before the list is through. The first when no edition used
        one, or used one the list no longer holds; none when the list is empty."""
        topics = self._config.weekly.personal_topics
        if not topics:
            return '', ''
        last = ''
        for record in self._earlier_issues(local, _LOOKBACK_EDITIONS):
            last = (record.get('weekly') or {}).get('personal_topic') or ''
            if last:
                break
        names = [entry.topic for entry in topics]
        chosen = topics[(names.index(last) + 1) % len(topics)] if last in names else topics[0]
        return chosen.topic, chosen.hint

    @staticmethod
    def _count_week(text: BriefingText, selection: BriefingSelection, week: Optional[WeeklyWindow],
                    census: WeeklyCensus) -> None:
        """The edition's census: its topics and their stories (the new ones among them), the stories listed under
        them, the dialogue's length and the closing segment's."""
        items = selection.numbered()
        shown = [items[index] for topic in text.topics for index in topic.stories]
        listed = [items[index] for index in text.also]
        late_since = week.late_since if week is not None else None

        def late(stories: List[BriefingItem]) -> int:
            return sum(1 for item in stories if late_since and item.sent_at and item.sent_at >= late_since)

        census.topics, census.stories, census.late = len(text.topics), len(shown), late(shown)
        census.also, census.also_late = len(listed), late(listed)
        lines = [line for topic in text.topics for line in topic.lines]
        census.lines, census.words = len(lines), sum(len(line.text.split()) for line in lines)
        summaries = [topic.summary for topic in text.topics if topic.summary]
        census.summaries, census.summary_words = len(summaries), sum(len(summary.split()) for summary in summaries)
        census.since_told = sum(len(topic.since_then) for topic in text.topics)
        census.since_topics = sum(1 for topic in text.topics if topic.since_then)
        census.off_record_lines = len(text.off_record)
        if not text.off_record:
            census.personal_topic = ''

    def _week_window(self, now: datetime, local: datetime, census: WeeklyCensus, selection: BriefingSelection,
                     timer: StageTimer) -> WeeklyWindow:
        """What the weekly edition's writer reads besides the stories, settled before the call — with 'since then'
        switched on, the later feed articles of its stories (no call, nothing spent)."""
        topic, hint = self._personal_topic(local)
        census.personal_topic = topic
        late_since = previous_slot(self._daily, now) if self._daily is not None else None
        later: List[SinceThenCandidate] = []
        if self._config.weekly.since_then.enabled:
            later, census.since_of = timer.time('since_then', lambda: since_then_candidates(
                selection, self._store, self._feeds, self._config.weekly.since_then, self._config.unlinked_sources))
            census.since_looked, census.since_found = True, len(later)
            census.since_stories = len({candidate.story for candidate in later})
        return WeeklyWindow(topics=self._config.weekly.topics, late_since=late_since, topic=topic, hint=hint,
                            since_then=later)

    # ── the run ──────────────────────────────────────────────────────────────

    def run(self, now: datetime, *, send: bool, force: bool = False, record: bool = True,
            recipients: Optional[Sequence[str]] = None, co_report: bool = False) -> BriefingRunResult:
        """Compose the issue for `now`; send it when `send`. `record` keeps the issue date so the same issue is
        not sent twice (a test send to another address passes False); `force` sends regardless; `co_report` opens
        the second correspondent's field report whatever this week's count (a test send or a preview only)."""
        config = self._config
        local = now.astimezone(ZoneInfo(config.timezone))
        result = BriefingRunResult(briefing_id=config.briefing_id, slot=local.date().isoformat())
        if send and record and not force and self._state.last_issue() == result.slot:
            result.skipped = f'issue {result.slot} already sent'
            return self._logged(result)
        if send and not force and is_day_off(config, now):
            result.skipped = 'a day off (skip_dates) — the next issue covers it'
            return self._logged(result)

        timer = StageTimer()
        selection = self.select(now, timer)
        logger.info('[BRIEFING] %s · %d top · %d tech · week ahead %d · writing', config.briefing_id,
                    len(selection.top), len(selection.tech), len(selection.week_ahead))
        result = replace(result, stories=selection.stories, top=len(selection.top), more=len(selection.more),
                         tech=len(selection.tech), tech_more=len(selection.tech_more),
                         week_ahead=len(selection.week_ahead), week_ahead_fresh=selection.week_ahead_fresh,
                         followed_up=sum(1 for entry in selection.week_ahead if entry.follow_ups),
                         repeats=selection.repeats,
                         episodes=len(selection.episodes), unconfirmed=len(selection.unconfirmed),
                         beat_top=selection.beat_top, beat_caught=selection.beat_caught)
        if not (selection.top or selection.tech or selection.week_ahead or selection.episodes):
            result.skipped = 'nothing in the window'
            return self._logged(result, timer)

        # The weekly edition's window, or the second correspondent's, settled before the call.
        weekly = config.format == 'weekly'
        window: Optional[CoWindow] = None
        week: Optional[WeeklyWindow] = None
        if weekly:
            result.weekly = WeeklyCensus()
            week = self._week_window(now, local, result.weekly, selection, timer)
        elif self._co_on:
            result.co = CoCensus()
            window = self._co_window(local, co_report, result.co)
        # Up to two answers; the last one within the word limit wins, else the shorter one goes out.
        attempts: List[Tuple[BriefingIssue, int, BriefingText, List[str]]] = []
        usd = 0.0
        if selection.top:
            prompt_date = f'{issue_date(config, now)} {local.year} ({local:%Y-%m-%d})'
            for _attempt in range(_WRITE_ATTEMPTS):
                try:
                    written: WrittenBriefing = timer.time('write', lambda: (
                        self._writer.write_weekly(selection, prompt_date, week) if week is not None
                        else self._writer.write(selection, prompt_date, window)))
                except (LLMError, BudgetExceededError) as exc:
                    usd += getattr(exc, 'usd', None) or 0.0      # a refused answer is paid for too
                    result.notes.append(f'writing failed: {type(exc).__name__}: {exc}')
                    continue
                usd += written.usd or 0.0
                if week is not None:
                    text, dropped = complete_weekly(selection, written.answer, config, week.since_then)
                    text, fallbacks = text.model_copy(update={'off_record_topic': week.topic,
                                                              'late_since': week.late_since}), 0
                else:
                    text, fallbacks = complete_text(selection, written.answer, config)
                    text, dropped = self._settle(text, window)
                attempts.append((render_issue(selection, text, config, now), fallbacks, text, dropped))
                if attempts[-1][0].words <= config.refuse_over_words:
                    break
        else:
            # No newsletter story: the mail intake may be stuck. No call is made; the issue says so.
            result.notes.append('no newsletter story in the window')
        result.usd = round(usd, 6)
        if attempts:
            within = [attempt for attempt in attempts if attempt[0].words <= config.refuse_over_words]
            issue, result.fallbacks, text, dropped = (within[-1] if within
                                                      else min(attempts, key=lambda attempt: attempt[0].words))
            if result.co is not None:
                result.co.dropped = dropped
            if result.weekly is not None:
                result.weekly.dropped = dropped
            if not within:
                result.notes.append(f'sent over the word limit: {issue.words} words (limit {config.refuse_over_words})')
        else:
            text, result.fallbacks = complete_text(selection, None, config)
            text, _dropped = self._settle(text, window)
            issue = render_issue(selection, text, config, now)
        researched = False
        if result.weekly is not None and self._research is not None and text.topics:
            # The second correspondent's web note per topic: after the words are settled, outside the word count.
            today = f'{issue_date(config, now)} {local.year}'
            text, run = timer.time('research', lambda: self._research.run(text, selection, today))
            census = result.weekly
            census.research_looked, census.research_topics, census.research_found = True, run.topics, run.found
            census.research_searches, census.research_dropped = run.searches, run.dropped
            census.research_failed, census.research_usd = run.failed, run.usd
            result.usd = round(result.usd + run.usd, 6)
            result.notes.extend(run.notes)
            researched = run.found > 0
        found: Dict[Tuple[str, int], StoryTile] = {}
        mascot = self._mascot_shown(text, result)
        if result.weekly is not None:
            self._count_week(text, selection, week, result.weekly)
        if config.shows_images or mascot is not None or researched:
            # Images for the chosen text only — the word count never depended on them — then the issue once more,
            # with its bold phrases, tiles and the mascot's pictures.
            if config.shows_images and self._images is not None:
                found = timer.time('images', lambda: self._story_images(text, result))
            issue = render_issue(selection, text, config, now, found, mascot)
            if config.markup:
                result.marked, result.bold = issue.marked, issue.bold
        result.words = issue.words
        result.preview = str(self._keep(issue, selection, local, found, text, result.co, result.weekly))
        if not send:
            return self._logged(result, timer)

        to = list(recipients) if recipients else list(config.recipients)
        if self._sender is None:
            result.error = 'outbound mail is not configured on this machine'
        elif not to:
            result.error = 'no recipients'
        else:
            logger.info('[BRIEFING] %s · sending to %d recipient(s)', config.briefing_id, len(to))
            sent = timer.time('send', lambda: self._sender.send(to, issue.subject, issue.text, issue.html,
                                                                issue.images))
            result.sent, result.refused, result.error, result.unsent = (sent.accepted, sent.refused, sent.error,
                                                                         sent.unsent)
            # An issue that reached anyone counts as sent: a rerun would send twice to those it reached. Whoever a
            # failure left out is in the census; a send with --to reaches them.
            if sent.accepted and record:
                self._state.record(result.slot, now)
        return self._logged(result, timer)

    def _mascot_shown(self, text: BriefingText, result: BriefingRunResult) -> Optional[MascotShown]:
        """The persona's portraits for this text: the issue's emotion (or its scene) in the byline, the sign-off in
        the signature under an outro or the editorial. With a second correspondent, her picture of the report's place
        beside it on a report day and her sign-off beside its own. The weekly edition shows both heads in their
        Saturday pictures where the set has them, and the two together above the closing segment. A text without an
        emotion (the call failed) was not written by the persona: no byline."""
        if self._mascot is None or not text.mood:
            return None
        persona = self._config.persona
        weekly = self._config.format == 'weekly'
        closing = bool(text.outro.strip() or text.editorial or text.off_record or text.topics)
        co_report = co_outro = pair = None
        try:
            if weekly:
                # Saturday at home: the edition's emotion, else its tone, among the weekend pictures — else the
                # weekday's choice, so a set without them still shows both heads.
                chosen = self._mascot.scene(WEEKEND, text.mood) or self._mascot.choose(text.mood, INTRO_MOMENTS)
            else:
                chosen = (self._mascot.scene(text.scene, text.mood) if text.scene else None) \
                    or self._mascot.choose(text.mood, INTRO_MOMENTS)
            intro = self._mascot.portrait(chosen, persona.picture_px)
            outro = self._mascot.portrait(self._mascot.sign_off(), persona.sign_off_px) if closing else None
            if self._co_on and text.field_report is not None:
                report = text.field_report
                co_report = self._co_mascot.portrait(self._co_mascot.on_location(report.place, report.mood),
                                                     persona.picture_px)
            elif self._co_on and weekly:
                # The weekly edition always has both heads: hers for the edition's emotion, her weekend picture
                # where the set has one, else among her pictures that name no place — she reports from nowhere in
                # particular on a Saturday.
                co_report = self._co_mascot.portrait(self._co_mascot.scene(WEEKEND, text.mood)
                                                     or self._co_mascot.on_location('', text.mood), persona.picture_px)
            if self._co_on and (text.editorial or (weekly and closing)):
                co_outro = self._co_mascot.portrait(self._co_mascot.sign_off(), persona.sign_off_px)
            if weekly and text.off_record:
                # The two together above the closing segment: the picture its topic names, else the general one.
                named = next((entry.picture for entry in self._config.weekly.personal_topics
                              if entry.topic == text.off_record_topic), '')
                pair = self._mascot.sticker(self._mascot.pair(named), persona.pair_px)
        except (OSError, ValueError) as exc:
            result.notes.append(f'mascot picture failed: {type(exc).__name__}')
            return None
        result.mood = text.mood
        result.mood_picture = intro.asset_id if intro is not None else ''
        result.outro_words = len(text.outro.split())
        if result.weekly is not None:
            result.weekly.pair_picture = pair.asset_id if pair is not None else ''
        name = persona.name or self._mascot.name
        if not self._co_on:
            return MascotShown(intro=intro, outro=outro, name=name, role=persona.role, pair=pair)
        co_name = persona.co.name or self._co_mascot.name
        census = result.co if result.co is not None else CoCensus()
        if text.field_report is not None:
            census.report_place = text.field_report.place
            census.report_picture = co_report.asset_id if co_report is not None else ''
            census.reports_week += 1
        census.editorial_lines = len(text.editorial)
        census.editorial_words = sum(len(line.text.split()) for line in text.editorial)
        census.scene = text.scene
        census.scene_picture = intro.asset_id if text.scene and intro is not None else ''
        marks: Dict[str, int] = {}
        for written in [*text.top, *text.tech, *text.feeds]:
            if written.by:
                who = co_name if written.by == 'co' else name
                marks[who] = marks.get(who, 0) + 1
        census.marks = marks
        return MascotShown(intro=intro, outro=outro, name=name, role=persona.role, co_name=co_name,
                           co_role=persona.co.role, co_report=co_report, co_outro=co_outro,
                           co_colour=self._co_mascot.colour, pair=pair)

    def _story_images(self, text: BriefingText, result: BriefingRunResult) -> Dict[Tuple[str, int], StoryTile]:
        """Each story — or weekly topic — of `image_sections` to its tile, by (section, index). A failure of the stage
        as a whole (the cache's disk, say) is a note: the issue goes out without images."""
        written = {'top': text.top, 'tech': text.tech, 'feeds': text.feeds, 'topics': text.topics}
        keys = [(name, index) for name in self._config.image_sections for index in range(len(written[name]))]
        result.image_slots = len(keys)
        try:
            # A person only when the headline names them: a spokesperson merely quoted is not what a story is about.
            images = self._images.resolve([
                [subject for subject in written[name][index].images
                 if subject.kind != 'person' or person_in_headline(written[name][index].title, subject.name)]
                for name, index in keys])
        except (OSError, httpx.HTTPError, ValueError) as exc:
            result.notes.append(f'images failed: {type(exc).__name__}')
            return {}
        result.image_census = self._images.census
        result.notes += self._images.census.notes
        found = {key: image for key, image in zip(keys, images) if image is not None}
        result.images = len(found)
        return found

    def _keep(self, issue: BriefingIssue, selection: BriefingSelection, local: datetime,
              images: Optional[Dict[Tuple[str, int], StoryTile]] = None, text: Optional[BriefingText] = None,
              co: Optional[CoCensus] = None, weekly: Optional[WeeklyCensus] = None) -> Path:
        """The rendered issue as a file — the record of what went out, and the preview of what would — and beside
        it the selection it was written from: every story with its source, tag and link, the episodes, the
        week-ahead items with their follow-ups, and each story's image (subject, item, file). What a reader asks
        about an issue later is answered from there. The kept page carries its images as `data:` URIs, so it opens
        on its own."""
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._directory / f'issue_{local:%Y-%m-%d_%H%M}.html'
        page = issue.html
        for image in issue.images:
            page = page.replace(f'cid:{image.cid}', f'data:image/{image.subtype};base64,'
                                                    f'{base64.b64encode(image.data).decode("ascii")}')
        path.write_text(page, encoding='utf-8')
        record: Dict[str, Any] = asdict(selection)
        if images:
            record['images'] = {f'{section} {index}': [{'kind': image.kind, 'subject': image.subject,
                                                        'item': image.item, 'commons': image.commons,
                                                        'licence': image.licence} for image in shows.images]
                                for (section, index), shows in images.items()}
        if text is not None and co is not None:
            # What the second correspondent showed — the memory this week's count reads.
            report = text.field_report
            record['co'] = {'report': {'section': report.section, 'index': report.index, 'place': report.place,
                                       'picture': co.report_picture} if report is not None else None,
                            'scene': text.scene or None, 'forced': co.forced}
            # Their own lines, which the next issues read so as not to echo them.
            record['written'] = {'report': report.text if report is not None else None,
                                 'editorial': [{'speaker': line.speaker, 'text': line.text}
                                               for line in text.editorial]}
        if text is not None and weekly is not None:
            # The topics as shown and the closing segment's topic — the memory the next edition's choice reads.
            record['weekly'] = {'topics': [{'title': topic.title, 'stories': topic.stories,
                                            **({'since_then': [{'title': later.title, 'url': later.url,
                                                                'published_at': later.published_at.isoformat()}
                                                               for later in topic.since_then]}
                                               if topic.since_then else {}),
                                            **({'research': topic.research.model_dump()}
                                               if topic.research is not None else {})}
                                           for topic in text.topics],
                                'also': text.also,
                                'personal_topic': weekly.personal_topic if text.off_record else '',
                                'off_record': [{'speaker': line.speaker, 'text': line.text}
                                               for line in text.off_record]}
        path.with_suffix('.json').write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str),
                                             encoding='utf-8')
        return path

    def _logged(self, result: BriefingRunResult, timer: Optional[StageTimer] = None) -> BriefingRunResult:
        if timer is not None:
            result.timings_ms = {timing.stage: round(timing.duration_ms) for timing in timer.timings}
        line = format_census(result)
        if result.error or result.notes or result.fallbacks:
            logger.warning('[BRIEFING] %s', line)
        else:
            logger.info('[BRIEFING] %s', line)
        return result


def format_census(result: BriefingRunResult) -> str:
    """One line, rendered whether or not anything went out:
    `daily 2026-12-01 · 38 stories · 5 top (4 on beat, 2 flagged) · 5 more · 2 tech · week ahead 9 (fresh) · 6 episodes,
    3 unconfirmed · 372 words · $0.0121 · match 41.2s · episodes 3.0s · week_ahead 0.4s · write 21.5s · sent 1`"""
    head = f'{result.briefing_id} {result.slot}'
    if result.skipped and not result.stories:
        return f'{head} · skipped: {result.skipped}'
    parts = [head, f'{result.stories} stories',
             f'{result.top} top ({result.beat_top} on beat, {result.beat_caught} flagged)', f'{result.more} more',
             f'{result.tech} tech' + (f' (+{result.tech_more} small)' if result.tech_more else ''),
             f'week ahead {result.week_ahead}' + (' (fresh)' if result.week_ahead_fresh
                                                  else f' ({result.followed_up} followed up)' if result.week_ahead
                                                  else ''),
             f'{result.episodes} episodes, {result.unconfirmed} unconfirmed']
    if result.repeats:
        parts.append(f'{result.repeats} shown recently, left out')
    if result.words:
        parts.append(f'{result.words} words')
    if result.usd is not None:
        parts.append(f'${result.usd:.4f}')
    if result.marked:
        parts.append(f'bold {result.bold}/{result.marked}')
    if result.image_census is not None:
        census = result.image_census
        parts.append(f'images {result.images}/{result.image_slots} ('
                     + (f'{census.splits} split, ' if census.splits else '')
                     + f'cache {census.cache_hits}/{census.lookups}, fetched {census.fetched})')
    if result.mood:
        # With a second correspondent the editorial replaces the outro, in the weekly edition the closing segment
        # does: their counts are in the `co` and `weekly` parts.
        dialogue = result.co is not None or result.weekly is not None
        parts.append(f'mood {result.mood} ({result.mood_picture or "no picture"})'
                     + ('' if dialogue else f', outro {result.outro_words} words' if result.outro_words
                        else ', no outro'))
    if result.weekly is not None:
        week = result.weekly
        line = f'weekly: {week.topics} topics ({week.stories} stories, {week.late} late)'
        if week.summaries:
            line += f' · summaries {week.summaries}, {week.summary_words} words'
        if week.also:
            line += f' · also {week.also} ({week.also_late} late)'
        if week.since_looked:
            line += (f' · since then: {week.since_found} found for {week.since_stories} of {week.since_of} stories'
                     f' · {week.since_told} told in {week.since_topics} topics')
        if week.research_looked:
            line += (f' · web: {week.research_topics} topics · {week.research_found} found · '
                     f'{week.research_searches} searches · {week.research_dropped} sentences dropped (no citation)'
                     + (f' · {week.research_failed} failed' if week.research_failed else '')
                     + f' · ${week.research_usd:.4f}')
        line += f' · dialogue {week.lines} lines, {week.words} words'
        line += (f' · off the record: {week.personal_topic}, {week.off_record_lines} lines '
                 f'({week.pair_picture or "no picture"})' if week.off_record_lines else ' · off the record —')
        line += ''.join(f' · {item} dropped' for item in week.dropped)
        parts.append(line)
    if result.co is not None:
        co = result.co
        week = f'{co.reports_week}/{co.reports_cap} this week' + (', forced' if co.forced else '')
        if co.apart:
            week += ', the last issue had one'
        line = (f'co: report {co.report_place} ({co.report_picture or "no picture"}) {week}' if co.report_place
                else f'co: no report ({week})')
        line += (f' · editorial {co.editorial_lines} lines, {co.editorial_words} words' if co.editorial_lines
                 else ' · no editorial')
        line += f' · scene {co.scene} ({co.scene_picture})' if co.scene else ' · scene —'
        if co.marks:
            line += ' · marks ' + ', '.join(f'{who} {count}' for who, count in co.marks.items())
        line += ''.join(f' · {item} dropped' for item in co.dropped)
        parts.append(line)
    if result.fallbacks:
        parts.append(f'{result.fallbacks} filled from their own headline')
    parts += [f'note: {note}' for note in result.notes]
    parts += [f'{stage} {ms / 1000:.1f}s' for stage, ms in result.timings_ms.items()]
    if result.skipped:
        parts.append(f'skipped: {result.skipped}')
    elif result.sent:
        delivery = f'sent {result.sent}' + (f', refused {len(result.refused)}' if result.refused else '')
        if result.error:
            delivery += f', {result.unsent} not reached: {result.error}'
        parts.append(delivery)
    elif result.error:
        parts.append(f'NOT SENT: {result.error}')
    elif result.refused:
        parts.append(f'NOT SENT: all {len(result.refused)} recipients refused')
    else:
        parts.append('preview only')
    return ' · '.join(parts)


def build_briefing_job(manager: AppConfigManager, database_url: str, briefing_id: str, *,
                       budget_guard: Optional[BudgetGuard] = None) -> BriefingJob:
    """Assemble one briefing from the configuration — the same for the scheduler and the CLI, so both use one
    model check, one provider and one instruction. A missing template or a model outside the allowlist fails
    here, at assembly, not on the morning of an issue."""
    config = manager.get_config()
    registry = manager.build_briefing_registry()
    briefing = registry.get(briefing_id)
    # The daily a weekly edition follows: an unknown id fails here, like a missing instruction.
    daily = (registry.get(briefing.weekly.daily_briefing)
             if briefing.format == 'weekly' and briefing.weekly.daily_briefing else None)
    allowed = config.llm.allowed_models
    if allowed and briefing.model not in allowed:
        raise ConfigurationError(f"briefing '{briefing_id}': model '{briefing.model}' is not in "
                                 f'llm.allowed_models {allowed}')
    mail_ids, feed_ids = split_sources(manager.build_source_set_registry().list_sets())
    if briefing.mail_source not in mail_ids:
        raise ConfigurationError(f"briefing '{briefing_id}': mail_source '{briefing.mail_source}' is not an "
                                 f'enabled e-mail source (enabled: {mail_ids})')
    try:
        account = resolve_account(config.outbound_mail, config.mail.mailboxes)
    except ValueError as exc:
        raise ConfigurationError(f'outbound_mail: {exc}') from exc
    provider = build_provider(config.llm, briefing.model, cost_recorder=CostRecorder(database_url, config.pricing),
                              section='briefing', pipeline_id=briefing_id, budget_guard=budget_guard)
    # The persona's pictures and cards: a missing index, card or picture fails here, at assembly, like a missing
    # instruction — the deploy script runs the same check before a restart.
    problems = cast_problems(briefing.persona,
                             briefing.weekly.personal_topics if briefing.format == 'weekly' else ())
    if problems:
        raise ConfigurationError(f"briefing '{briefing_id}': " + '; '.join(problems))
    mascot = co_mascot = None
    co_card: Optional[Path] = None
    if briefing.persona.enabled:
        try:
            mascot = Mascot(Path(briefing.persona.assets))
            if briefing.persona.co.enabled:
                co_mascot = Mascot(Path(briefing.persona.assets), briefing.persona.co.character)
                co_card = Path(briefing.persona.co.card) if briefing.persona.co.card else co_mascot.card
        except (OSError, ValueError) as exc:
            raise ConfigurationError(f"briefing '{briefing_id}': persona assets: {exc}") from exc
    writer = BriefingWriter(provider, PromptBuilder(manager.get_prompt_dirs()), briefing,
                            config.pricing.models.get(briefing.model), co_card=co_card,
                            co_name=(briefing.persona.co.name or co_mascot.name) if co_mascot is not None else '')
    store = PgVectorStore(config.vector_store, database_url, dimensions=config.embedding.dimensions,
                          embedding_model=config.embedding.model)
    # Images only where an issue shows them (a daily with markup, a weekly edition with pictures per topic): the
    # resolver makes requests to Wikimedia, which a briefing without them never does.
    images = (StoryImages(ImageCache(Path(briefing.image_cache_dir)), contact=briefing.image_contact,
                          deadline_seconds=briefing.image_deadline_seconds) if briefing.shows_images else None)
    research = None
    if briefing.format == 'weekly' and briefing.weekly.research.enabled:
        # The web note: its own model (the briefing's by default), its own instruction, billed per search.
        setting = briefing.weekly.research
        model = setting.model or briefing.model
        if allowed and model not in allowed:
            raise ConfigurationError(f"briefing '{briefing_id}': research model '{model}' is not in "
                                     f'llm.allowed_models {allowed}')
        provider_of_research = OpenAIResearchProvider(
            config.llm, model, max_searches=setting.max_searches, context_size=setting.context_size,
            per_1k_calls=config.pricing.tools.web_search_per_1k_calls, price=config.pricing.models.get(model),
            blocked_domains=setting.blocked_domains, cost_recorder=CostRecorder(database_url, config.pricing),
            section='briefing_research', pipeline_id=briefing_id, budget_guard=budget_guard)
        research = WeeklyResearch(provider_of_research, PromptBuilder(manager.get_prompt_dirs()), briefing,
                                  co_card, (briefing.persona.co.name or co_mascot.name) if co_mascot is not None
                                  else '',
                                  lead_name=(briefing.persona.name or mascot.name) if mascot is not None else '')
    return BriefingJob(briefing, database_url=database_url, store=store, mail_store=MailStore(database_url),
                       feed_source_ids=feed_ids, writer=writer,
                       sender=MailSender(account) if account is not None else None, images=images,
                       mascot=mascot, co_mascot=co_mascot, daily=daily, research=research)
