"""The briefing's one paid call — the chosen stories in, the issue's prose out (the operator's briefing, step 2).

The selection is made by rule before this runs (`briefing_selector.py`); the model only writes. It receives the
stories' extracted facts as data, each with its index, and returns a title and a short text per story carrying that
index, plus the week-ahead lines. `complete_text` pairs the answer with the selection by index; a story the answer
left out is shown with its own headline and facts, and an issue whose call failed entirely is shown that way
throughout — an issue always goes out. With `markup` on, the answer also carries per written story a bold key
phrase and the subjects its image may show (`MarkedBriefingAnswer`); the schema asks for them only then, so an
instruction never meets fields it does not explain. Written as a persona (`persona` on), the instruction also
reads the persona's character card, and the answer names one emotion for the issue (`mood`, from the mascot's closed
list) and may add closing lines (`outro`). With a second correspondent (`persona.co`), both cards go in, every
written story carries who covers it (`by`), and the outro gives way to her field report (when the data opens one),
an editorial of two and the persona's scene (`CoBriefingAnswer`). The call goes through the provider seam like the mail extract (`core/mail/mail_extractor.py`):
budget guard, retry loop, one `cost_log` row per attempt under its own section, and a versioned instruction whose
body hash is resolved at assembly, so a missing template fails before the first issue rather than at 06:00.
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Type, TypeVar

from pydantic import ValidationError

from finiexragengine.core.digest.briefing_selector import local_time, site
from finiexragengine.core.llm.abstract_llm_provider import AbstractLLMProvider
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.exceptions.ragengine_errors import LLMError
from finiexragengine.types.config_types.app_config_types import ModelPrice
from finiexragengine.types.config_types.briefing_types import WEEKLY_LEAD_SINCE, WEEKLY_SINCE_THEN_SINCE, BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingAnswer,
    BriefingItem,
    BriefingSelection,
    BriefingText,
    CoBriefingAnswer,
    CoItem,
    CoMarkedBriefingAnswer,
    CoMarkedItem,
    CoWindow,
    FollowedWeeklyAnswer,
    FollowedWeeklyTopic,
    IndexedItem,
    IndexedLine,
    LedWeeklyAnswer,
    LedWeeklyTopic,
    MarkedBriefingAnswer,
    MarkedItem,
    PersonaBriefingAnswer,
    PersonaMarkedBriefingAnswer,
    SinceThenCandidate,
    SinceThenLink,
    WeeklyAnswer,
    WeeklyWindow,
    WrittenBriefing,
    WrittenItem,
    WrittenTopic,
)

Indexed = TypeVar('Indexed', IndexedItem, IndexedLine)
# A fallback text: the facts' first sentence, cut at this many words.
_FALLBACK_WORDS = 30
# A weekly topic's summary: whole sentences up to this many words (the instruction asks for one to four).
_SUMMARY_WORDS = 80

# How much of a story's facts reaches the model. A story's facts run to a few sentences; the cap only stops an
# extract that ran long from carrying a whole newsletter into every issue.
_FACTS_CHARS = 1500              # a story may run to ~120 words, so the writer needs the whole extract
_CONTEXT_CHARS = 500              # per matched feed article's summary lent as context
_WEEK_AHEAD_CHARS = 300
_MORE_CHARS = 300                 # one line each: the headline carries it, the facts only anchor the figures
_TRIGGER_CHARS = 500              # the summary of the article that set an alarm off


def clip_sentences(text: str, chars: int) -> str:
    """Whole sentences up to `chars` characters; a first sentence longer than that is cut at a word end and marked
    with ' …'. Never mid-word: the model copies what it is given, and a text cut mid-word once ended an outcome line
    in '… Senator John Kenn'."""
    text = ' '.join((text or '').split())
    if len(text) <= chars:
        return text
    kept = ''
    for sentence in re.split(r'(?<=[.!?])\s+', text):
        longer = f'{kept} {sentence}'.strip()
        if len(longer) > chars:
            break
        kept = longer
    if kept:
        return kept
    return text[:chars].rsplit(' ', 1)[0].rstrip(',;:–-') + ' …'


def writer_input(selection: BriefingSelection, co: Optional[CoWindow] = None) -> Dict[str, Any]:
    """The data block the instruction reads — facts only, no links, tags or engine numbers: the model writes
    the prose, and everything it must not alter is added by the renderer afterwards. With a second correspondent it
    also says whether her field report is open today and which scenes are, with when each fits, and lends the lines
    both wrote in the last issues."""
    def stories(items: Sequence[BriefingItem], chars: int, context: bool = False) -> List[Dict[str, Any]]:
        found = []
        for index, item in enumerate(items):
            entry: Dict[str, Any] = {'index': index, 'headline': item.headline,
                                     'facts': clip_sentences(item.facts, chars)}
            if context and item.context:
                entry['context'] = [clip_sentences(text, _CONTEXT_CHARS) for text in item.context]
            found.append(entry)
        return found
    data: Dict[str, Any] = {'top': stories(selection.top, _FACTS_CHARS, context=True),
            'more': stories(selection.more, _MORE_CHARS),
            'tech': stories(selection.tech, _FACTS_CHARS, context=True),
            'tech_more': stories(selection.tech_more, _MORE_CHARS),
            'feeds': [{'index': index, 'headline': episode.trigger_title,
                       'facts': clip_sentences(episode.trigger_summary, _TRIGGER_CHARS)}
                      for index, episode in enumerate(selection.unconfirmed)],
            'week_ahead_fresh': selection.week_ahead_fresh,
            'week_ahead': [{'item': entry.headline, 'facts': clip_sentences(entry.facts, _WEEK_AHEAD_CHARS),
                            'follow_ups': [{'source': follow.source, 'text': follow.text}
                                           for follow in entry.follow_ups]}
                           for entry in selection.week_ahead]}
    if co is not None:
        data['field_report_open'] = co.report
        data['scenes'] = [{'scene': name, 'when': when} for name, when in co.scenes.items()]
        if co.recent:
            # What both wrote in the last issues — read so as not to echo its openings and turns (from v13).
            data['recent_lines'] = list(co.recent)
    return data


def weekly_input(selection: BriefingSelection, week: WeeklyWindow, config: BriefingConfig) -> Dict[str, Any]:
    """The weekly edition's data block: the week's stories as one numbered list (top, then tech), each with when it
    arrived and whether it is new since the daily's last issue (`late`) — and, with 'since then', the later feed
    articles near it, numbered across the edition — the most topics, and the closing segment's topic. Facts only,
    like the daily's: never a link."""
    later: Dict[int, List[Dict[str, Any]]] = {}
    for candidate in week.since_then:
        later.setdefault(candidate.story, []).append({
            'n': candidate.n, 'headline': candidate.title, 'source': site(candidate.url),
            'arrived': local_time(candidate.published_at, config),
            **({'facts': clip_sentences(candidate.summary, _CONTEXT_CHARS)} if candidate.summary.strip() else {})})
    stories = []
    for index, item in enumerate(selection.numbered()):
        entry: Dict[str, Any] = {'index': index, 'headline': item.headline,
                                 'facts': clip_sentences(item.facts, _FACTS_CHARS)}
        if item.context:
            entry['context'] = [clip_sentences(text, _CONTEXT_CHARS) for text in item.context]
        if item.sent_at is not None:
            entry['arrived'] = local_time(item.sent_at, config)
        entry['late'] = bool(week.late_since and item.sent_at and item.sent_at >= week.late_since)
        if index in later:
            entry['since_then'] = later[index]
        stories.append(entry)
    return {'stories': stories, 'topics_max': week.topics,
            'personal_topic': {'topic': week.topic, 'hint': week.hint} if week.topic else None}


def clip_words(text: str, words: int) -> str:
    """Whole sentences up to `words` words; a first sentence longer than that is cut at a word and marked ' …'."""
    kept: List[str] = []
    for sentence in re.split(r'(?<=[.!?])\s+', ' '.join((text or '').split())):
        if not sentence:
            continue
        if len(' '.join(kept + [sentence]).split()) > words:
            if not kept:
                return ' '.join(sentence.split()[:words]) + ' …'
            break
        kept.append(sentence)
    return ' '.join(kept)


def weekly_shape(config: BriefingConfig) -> Type[WeeklyAnswer]:
    """The weekly answer model for the instruction's version: topics with a summary and image subjects from the
    version that asks for them, so an earlier version's answer keeps the shape it was written for."""
    followed = WEEKLY_SINCE_THEN_SINCE.get(config.prompt_name)
    if followed is not None and config.prompt_version >= followed:
        return FollowedWeeklyAnswer
    since = WEEKLY_LEAD_SINCE.get(config.prompt_name)
    return LedWeeklyAnswer if since is not None and config.prompt_version >= since else WeeklyAnswer


def complete_weekly(selection: BriefingSelection, answer: WeeklyAnswer, config: BriefingConfig,
                    since_then: Sequence[SinceThenCandidate] = ()) -> Tuple[BriefingText, List[str]]:
    """The weekly answer as the code allows it, and what was dropped: a story index outside the list or already
    in an earlier topic is ignored, a topic left without a story or without a line is dropped, and topics past
    `weekly.topics` are cut. A topic without a title takes its first story's headline. A led topic (v3) keeps its
    summary within `_SUMMARY_WORDS` — without one, its first story's facts in the same measure — and its image
    subjects. A followed topic (v5) keeps the later articles it names that belong to its own stories, each once; any
    other number is dropped. The stories no topic took
    are listed under the topics (`also`), in the order they arrived, so the reader still sees the whole week. When
    no topic is left, the edition shows the week's stories with their own headlines and facts — an issue always
    goes out."""
    count = len(selection.numbered())
    used: Set[int] = set()
    told: Set[int] = set()
    topics: List[WrittenTopic] = []
    dropped: List[str] = []
    for topic in answer.topics:
        stories: List[int] = []
        for index in topic.stories:
            if 0 <= index < count and index not in used and index not in stories:
                stories.append(index)
        lines = [line for line in topic.lines if line.text.strip()]
        if not stories or not lines:
            dropped.append(f'topic "{topic.title.strip()[:40]}" ({"no story" if not stories else "no dialogue"})')
            continue
        if len(topics) == config.weekly.topics:
            dropped.append(f'topic "{topic.title.strip()[:40]}" (over {config.weekly.topics})')
            continue
        used.update(stories)
        title = topic.title.strip() or selection.numbered()[stories[0]].headline
        summary, images = '', []
        if isinstance(topic, LedWeeklyTopic):
            summary = clip_words(topic.summary.strip() or selection.numbered()[stories[0]].facts, _SUMMARY_WORDS)
            images = list(topic.images)
        links: List[SinceThenLink] = []
        if isinstance(topic, FollowedWeeklyTopic):
            for n in topic.since_then:
                if not (0 <= n < len(since_then)) or n in told or since_then[n].story not in stories:
                    reason = ('unknown' if not (0 <= n < len(since_then)) else 'told twice' if n in told
                              else 'not its stories\'')
                    dropped.append(f'since then {n} ({reason})')
                    continue
                told.add(n)
                later = since_then[n]
                links.append(SinceThenLink(title=later.title, site=site(later.url), published_at=later.published_at,
                                           url=later.url))
        topics.append(WrittenTopic(title=title, stories=stories, lines=lines, summary=summary, images=images,
                                   since_then=links))
    off_record = [line for line in answer.off_record if line.text.strip()]
    if not topics:
        text, _fallbacks = complete_text(selection, None, config)
        return text.model_copy(update={'mood': answer.mood, 'off_record': off_record}), dropped + ['every topic']
    items = selection.numbered()
    also = sorted((index for index in range(count) if index not in used),
                  key=lambda index: (items[index].sent_at is None,
                                     items[index].sent_at or datetime.min.replace(tzinfo=timezone.utc)))
    return BriefingText(intro=answer.intro, top=[], more=[], tech=[], tech_more=[], week_ahead=[], today=[],
                        outcomes=[], mood=answer.mood, topics=topics, off_record=off_record, also=also), dropped


class BriefingWriteError(LLMError):
    """An answer that does not fit the schema — paid for all the same, so the cost travels with the error."""

    def __init__(self, message: str, usd: Optional[float]) -> None:
        super().__init__(message)
        self.usd = usd


def first_sentence(facts: str) -> str:
    """The facts' first sentence, at most `_FALLBACK_WORDS` words — a story's text when the answer had none."""
    sentence = re.split(r'(?<=[.!?])\s+', facts.strip(), maxsplit=1)[0] if facts.strip() else ''
    words = sentence.split()
    return ' '.join(words[:_FALLBACK_WORDS]) + (' …' if len(words) > _FALLBACK_WORDS else '')


def _by_index(entries: Sequence[Indexed], count: int) -> Dict[int, Indexed]:
    """The first entry per index inside `[0, count)`; an index out of range or given twice is ignored."""
    picked: Dict[int, Indexed] = {}
    for entry in entries:
        if 0 <= entry.index < count and entry.index not in picked:
            picked[entry.index] = entry
    return picked


def _written(entry: IndexedItem) -> WrittenItem:
    """A written story as the renderer reads it, with its markup when the answer carried one."""
    by = entry.by if isinstance(entry, (CoItem, CoMarkedItem)) else ''
    if isinstance(entry, MarkedItem):
        return WrittenItem(title=entry.title, text=entry.text, bold=entry.bold, images=list(entry.images), by=by)
    return WrittenItem(title=entry.title, text=entry.text, by=by)


def complete_text(selection: BriefingSelection, answer: Optional[BriefingAnswer],
                  config: BriefingConfig) -> Tuple[BriefingText, int]:
    """The text the renderer reads, aligned item for item with the selection, and how many items had to be filled
    from their own headline and facts. Without an answer (no story arrived, or the call failed), every item is
    filled that way, the week-ahead preview is its items' headlines, and the intro says why."""
    fallbacks = 0

    def items(chosen: Sequence[BriefingItem], written: Sequence[IndexedItem]) -> List[WrittenItem]:
        nonlocal fallbacks
        picked = _by_index(written, len(chosen))
        result: List[WrittenItem] = []
        for index, item in enumerate(chosen):
            entry = picked.get(index)
            if entry is None or not entry.title.strip():
                fallbacks += 1
                result.append(WrittenItem(title=item.headline, text=first_sentence(item.facts)))
            else:
                result.append(_written(entry))
        return result

    def lines(chosen: Sequence[BriefingItem], written: Sequence[IndexedLine]) -> List[str]:
        nonlocal fallbacks
        picked = _by_index(written, len(chosen))
        result: List[str] = []
        for index, item in enumerate(chosen):
            entry = picked.get(index)
            if entry is None or not entry.line.strip():
                fallbacks += 1
                result.append(item.headline)
            else:
                result.append(entry.line)
        return result

    def feeds(written: Sequence[IndexedItem]) -> List[WrittenItem]:
        # An alarm's own headline and summary stand in for a missing text, like a story's.
        nonlocal fallbacks
        picked = _by_index(written, len(selection.unconfirmed))
        result: List[WrittenItem] = []
        for index, episode in enumerate(selection.unconfirmed):
            entry = picked.get(index)
            if entry is None or not entry.title.strip():
                fallbacks += 1
                result.append(WrittenItem(title=episode.trigger_title or episode.symbol,
                                          text=first_sentence(episode.trigger_summary)))
            elif not episode.trigger_summary.strip():
                # An alarm whose article had no summary gave the model nothing but a headline: whatever text it
                # wrote is filler ('… carries the report.', 2026-12-14). The title and its image subjects stay.
                written_item = _written(entry)
                result.append(written_item.model_copy(update={'text': '', 'bold': ''}))
            else:
                result.append(_written(entry))
        return result

    if answer is None:
        intro = config.labels['unwritten'] if selection.top else config.labels['no_stories']
        fresh = [entry.headline for entry in selection.week_ahead] if selection.week_ahead_fresh else []
        text = BriefingText(intro=intro, top=items(selection.top, []), more=lines(selection.more, []),
                            tech=items(selection.tech, []), tech_more=lines(selection.tech_more, []),
                            feeds=feeds([]), week_ahead=fresh, today=[], outcomes=[])
        return text, fallbacks
    text = BriefingText(intro=answer.intro, top=items(selection.top, answer.top),
                        more=lines(selection.more, answer.more), tech=items(selection.tech, answer.tech),
                        tech_more=lines(selection.tech_more, answer.tech_more), feeds=feeds(answer.feeds),
                        week_ahead=answer.week_ahead, today=answer.today, outcomes=answer.outcomes,
                        mood=getattr(answer, 'mood', ''), outro=getattr(answer, 'outro', ''),
                        field_report=getattr(answer, 'field_report', None),
                        editorial=list(getattr(answer, 'editorial', [])), scene=getattr(answer, 'scene', ''))
    return text, fallbacks


def answer_shape(config: BriefingConfig) -> Type[BriefingAnswer]:
    """The answer model for the briefing's switches — only the fields its instruction explains."""
    if config.persona.enabled and config.persona.co.enabled:
        return CoMarkedBriefingAnswer if config.markup else CoBriefingAnswer
    if config.persona.enabled:
        return PersonaMarkedBriefingAnswer if config.markup else PersonaBriefingAnswer
    return MarkedBriefingAnswer if config.markup else BriefingAnswer


class BriefingWriter:
    """Writes one issue's prose with the briefing's instruction and model."""

    def __init__(self, provider: AbstractLLMProvider, prompts: PromptBuilder, config: BriefingConfig,
                 price: Optional[ModelPrice], co_card: Optional[Path] = None, co_name: str = '') -> None:
        self._provider = provider
        self._prompts = prompts
        self._config = config
        self._price = price
        self._co_name = co_name
        # Resolved once: a missing template fails at assembly, not on the morning of an issue.
        self._prompt_hash = prompts.metadata(config.prompt_name, str(config.prompt_version)).content_hash
        # The persona's character card, read once; a missing card fails at assembly too. The second correspondent's
        # card is handed in by the assembly, which resolves it from the set's index.
        self._card = Path(config.persona.card).read_text(encoding='utf-8') if config.persona.enabled else ''
        self._co_card = Path(co_card).read_text(encoding='utf-8') if co_card is not None else ''

    @property
    def prompt_hash(self) -> str:
        return self._prompt_hash

    def write(self, selection: BriefingSelection, issue_date: str, co: Optional[CoWindow] = None) -> WrittenBriefing:
        """One issue's prose; `co` says what the second correspondent may do today (None = none configured)."""
        config = self._config
        # With a second correspondent the instruction always reads her card (the schema asks for her fields); a
        # caller that names no window opens nothing.
        co = (co or CoWindow(report=False, scenes={})) if self._co_card else None
        prompt = self._prompts.render(
            config.prompt_name, str(config.prompt_version), title=config.title, max_words=config.max_words,
            issue_date=issue_date, data=json.dumps(writer_input(selection, co), ensure_ascii=False),
            persona=self._card, persona_name=config.persona.name,
            co=self._co_card if co is not None else '', co_name=self._co_name, co_role=config.persona.co.role)
        # The marked and persona schemas only for an instruction that explains them (checked against the version).
        return self._ask(prompt, answer_shape(config))

    def write_weekly(self, selection: BriefingSelection, issue_date: str, week: WeeklyWindow) -> WrittenBriefing:
        """The weekly edition's dialogue: the week's stories, both cards and the closing segment's topic in, the
        topics and their lines out (`WeeklyAnswer`)."""
        config = self._config
        prompt = self._prompts.render(
            config.prompt_name, str(config.prompt_version), title=config.title, max_words=config.max_words,
            issue_date=issue_date, data=json.dumps(weekly_input(selection, week, config), ensure_ascii=False),
            persona=self._card, persona_name=config.persona.name, co=self._co_card, co_name=self._co_name,
            co_role=config.persona.co.role, topics_max=week.topics)
        return self._ask(prompt, weekly_shape(config))

    def _ask(self, prompt: str, shape: Type[Any]) -> WrittenBriefing:
        """One structured call: the answer checked against `shape`, its cost priced — an answer outside the schema
        is an error that carries what it cost."""
        completion = self._provider.complete_structured(prompt, shape.model_json_schema())
        usage = completion.usage
        usd = (round(usage.prompt_tokens / 1000 * self._price.input_per_1k
                     + usage.completion_tokens / 1000 * self._price.output_per_1k, 6)
               if self._price is not None else None)
        try:
            answer = shape(**completion.data)
        except ValidationError as exc:
            raise BriefingWriteError(f'briefing: answer does not match the schema ({exc.error_count()} errors)',
                                     usd) from exc
        return WrittenBriefing(answer=answer, prompt_tokens=usage.prompt_tokens,
                               completion_tokens=usage.completion_tokens, usd=usd, served_model=completion.model)
