"""The weekly edition's web note — the second correspondent looks up what became of each topic.

After the topics are written, each one goes to a research provider (`AbstractResearchProvider`): the model searches
the web for what happened or was said after the report and answers in a few sentences in her voice, citing its
sources. The answer brings facts from outside the engine, so it never enters the dialogue, whose facts come only
from the engine's own data; it stands apart under the dialogue. The instruction is given the topic's dialogue as
the reader has just read it (from `briefing_research` v2 on; an earlier version ignores it), so the note adds to it
instead of repeating it. The code keeps only what a citation carries:

- the citation marks the provider writes into the text (`([site](address))`) are taken out, and each citation is
  attached to the sentence it stands in or right after;
- a sentence without a citation is dropped and counted, and at most `max_sentences` are kept;
- an address loses its tracking parameters (`utm_*`), only https addresses count, each site is listed once;
- a bold byline the model put in front of its text and any emphasis marks are taken out;
- an answer of NOTHING, or nothing left, means no note.

A failed call costs the topic its note, never the edition.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from finiexragengine.core.digest.briefing_selector import local_time, site
from finiexragengine.core.llm.abstract_research_provider import AbstractResearchProvider
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.exceptions.ragengine_errors import BudgetExceededError, LLMError
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingSelection,
    BriefingText,
    ResearchNote,
    ResearchSource,
    WrittenTopic,
)
from finiexragengine.types.llm_types import ResearchAnswer, ResearchCitation

# A span the provider marks as a citation and that is only its link mark: '([site](address))' or '[site](address)'.
_CITATION_MARK = re.compile(r'^\s*\(?\s*\[[^\]]*\]\([^)\s]*\)\s*\)?\s*$')
_PARENTHESISED_LINK = re.compile(r'\(\s*\[[^\]]*\]\([^)\s]*\)\s*\)')
_MARKDOWN_LINK = re.compile(r'\[([^\]]*)\]\([^)\s]*\)')
_BARE_URL = re.compile(r'https?://\S+')
# A bold label in front of a sentence ('**Name, role** On Monday …'): a byline the model added, never content.
_LEADING_LABEL = re.compile(r'^\s*(\*\*|__)[^*_]{1,80}?\1\s+(?=\S)')
_EMPHASIS = re.compile(r'(\*\*|__|\*)(\S(?:.*?\S)?)\1')
# A sentence ends at . ! or ? (and a closing quote or bracket) before whitespace and a capital or an opening quote —
# not after a single capital letter ('U.S. officials'), and not before a number ('Dec. 21').
_SENTENCE_END = re.compile(r'[.!?]["\'”’)\]]*\s+(?=[A-Z"“‘(])')


@dataclass
class ResearchRun:
    """What one edition's research did: the topics asked, those with a note, the searches billed, the sentences
    dropped for want of a citation, the calls that failed, the cost, and a note per failure."""
    topics: int = 0
    found: int = 0
    searches: int = 0
    dropped: int = 0
    failed: int = 0
    usd: float = 0.0
    notes: List[str] = field(default_factory=list)


def clean_url(url: str) -> str:
    """The address without tracking parameters (`utm_*`); '' for anything but an https address."""
    parts = urlsplit((url or '').strip())
    if parts.scheme != 'https' or not parts.netloc:
        return ''
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                       if not key.lower().startswith('utm_')])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def _sentences(text: str) -> List[Tuple[int, int]]:
    """The `[start, end)` of each sentence of `text`."""
    spans, start = [], 0
    for match in _SENTENCE_END.finditer(text):
        before = text[max(0, match.start() - 2):match.start()]
        if re.fullmatch(r'(^|[\s.])[A-Z]', before) or (match.start() == 1 and text[0].isupper()):
            continue                                        # 'U.S.' — an initial, not a sentence's end
        spans.append((start, match.end()))
        start = match.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def _tidy(sentence: str) -> str:
    """A sentence as the note shows it: no byline label, no emphasis marks, no link marks, no bare address, single
    spaces."""
    sentence = _LEADING_LABEL.sub('', sentence)
    sentence = _EMPHASIS.sub(lambda match: match.group(2), sentence)
    sentence = _PARENTHESISED_LINK.sub('', sentence)
    sentence = _MARKDOWN_LINK.sub(lambda match: match.group(1), sentence)
    sentence = _BARE_URL.sub('', sentence)
    sentence = re.sub(r'\(\s*\)', '', sentence)
    sentence = ' '.join(sentence.split())
    return re.sub(r'\s+([.,;:!?])', r'\1', sentence)


def cited_note(answer: ResearchAnswer, max_sentences: int) -> Tuple[Optional[ResearchNote], int]:
    """The note a researched answer allows, and how many of its sentences were dropped for want of a citation."""
    text = answer.text or ''
    if not text.strip() or text.strip().strip('.').upper() == 'NOTHING':
        return None, 0
    # Take the citation marks out of the text, remembering where each citation stood in what is left.
    pieces: List[str] = []
    marks: List[Tuple[int, ResearchCitation]] = []
    cursor = length = 0
    for citation in sorted(answer.citations, key=lambda c: (c.start, c.end)):
        start = min(max(citation.start, cursor), len(text))
        end = min(max(citation.end, start), len(text))
        pieces.append(text[cursor:start])
        length += start - cursor
        span = text[start:end]
        if span and _CITATION_MARK.match(span):
            marks.append((length, citation))                # the mark goes; the citation stays where it was
        else:
            pieces.append(span)                             # a citation over real words keeps them
            length += len(span)
            marks.append((length, citation))
        cursor = end
    pieces.append(text[cursor:])
    cleaned = ''.join(pieces)
    spans = _sentences(cleaned)
    cited: Dict[int, List[ResearchCitation]] = {}
    for position, citation in marks:
        # A citation belongs to the sentence it stands in, or to the one it follows.
        owner = max((index for index, (start, _end) in enumerate(spans) if start < position), default=0)
        cited.setdefault(owner, []).append(citation)
    kept: List[str] = []
    sources: List[ResearchSource] = []
    seen = set()
    dropped = 0
    for index, (start, end) in enumerate(spans):
        sentence = _tidy(cleaned[start:end])
        if not sentence:
            continue
        addresses = [(clean_url(c.url), c.title) for c in cited.get(index, [])]
        addresses = [(url, title) for url, title in addresses if url]
        if not addresses:
            dropped += 1
            continue
        if len(kept) == max_sentences:
            continue
        kept.append(sentence)
        for url, title in addresses:
            # One link per site: the note names its sources by site, and the same site twice reads as a slip.
            if site(url) not in seen:
                seen.add(site(url))
                sources.append(ResearchSource(url=url, site=site(url), title=' '.join(title.split())[:120]))
    if not kept:
        return None, dropped
    return ResearchNote(sentences=kept, sources=sources), dropped


class WeeklyResearch:
    """Asks the research provider once per written topic, in the second correspondent's voice, and keeps what the
    citations carry."""

    def __init__(self, provider: AbstractResearchProvider, prompts: PromptBuilder, config: BriefingConfig,
                 co_card: Optional[Path], co_name: str, lead_name: str = '') -> None:
        self._provider = provider
        self._prompts = prompts
        self._config = config
        self._research = config.weekly.research
        self._co_name = co_name
        self._lead_name = lead_name
        # Resolved once: a missing template or card fails at assembly, not on the morning of an edition.
        prompts.metadata(self._research.prompt_name, str(self._research.prompt_version))
        self._co_card = Path(co_card).read_text(encoding='utf-8') if co_card is not None else ''

    def prompt(self, topic: WrittenTopic, selection: BriefingSelection, today: str) -> str:
        """The instruction for one topic: her card, the topic's title and summary, when it was reported, the
        topic's dialogue (one line per turn, by name), today."""
        items = selection.numbered()
        reported = ', '.join(local_time(items[index].sent_at, self._config)
                             for index in topic.stories if items[index].sent_at is not None)
        summary = topic.summary or items[topic.stories[0]].facts
        # The dialogue as the reader has just read it, so the note can leave out what was already said in it.
        told = '\n'.join(f'{self._co_name if line.speaker == "co" else (self._lead_name or "Lead")}: {line.text}'
                         for line in topic.lines)
        return self._prompts.render(self._research.prompt_name, str(self._research.prompt_version),
                                    co=self._co_card, co_name=self._co_name, title=topic.title, summary=summary,
                                    reported=reported, told=told, today=today,
                                    max_sentences=self._research.max_sentences)

    def run(self, text: BriefingText, selection: BriefingSelection, today: str) -> Tuple[BriefingText, ResearchRun]:
        """The text with each topic's note where one was found, and what the research did."""
        run = ResearchRun()
        topics: List[WrittenTopic] = []
        for topic in text.topics:
            run.topics += 1
            try:
                answer = self._provider.research(self.prompt(topic, selection, today))
            except (LLMError, BudgetExceededError) as exc:
                run.failed += 1
                run.usd += getattr(exc, 'usd', None) or 0.0
                run.notes.append(f'research failed for "{topic.title[:40]}": {type(exc).__name__}: {exc}')
                topics.append(topic)
                continue
            run.searches += answer.searches
            run.usd += answer.usd
            note, dropped = cited_note(answer, self._research.max_sentences)
            run.dropped += dropped
            if note is not None:
                run.found += 1
            topics.append(topic.model_copy(update={'research': note}))
        run.usd = round(run.usd, 6)
        return text.model_copy(update={'topics': topics}), run
