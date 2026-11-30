"""The briefing's one paid call — the chosen stories in, the issue's prose out (the operator's briefing, step 2).

The selection is made by rule before this runs (`briefing_selector.py`); the model only writes. It receives the
stories' extracted facts as data and returns, item for item in the same order, a title and a short text, plus the
week-ahead lines. The call goes through the provider seam like the mail extract (`core/mail/mail_extractor.py`):
budget guard, retry loop, one `cost_log` row per attempt under its own section, and a versioned instruction whose
body hash is resolved at assembly, so a missing template fails before the first issue rather than at 06:00.
"""
import json
from typing import Any, Dict, Optional

from pydantic import ValidationError

from finiexragengine.core.llm.abstract_llm_provider import AbstractLLMProvider
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.exceptions.ragengine_errors import LLMError
from finiexragengine.types.config_types.app_config_types import ModelPrice
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import BriefingItem, BriefingSelection, BriefingText, WrittenBriefing

# How much of a story's facts reaches the model. A story's facts run to a few sentences; the cap only stops an
# extract that ran long from carrying a whole newsletter into every issue.
_FACTS_CHARS = 600
_WEEK_AHEAD_CHARS = 300
_MORE_CHARS = 300                 # one line each: the headline carries it, the facts only anchor the figures


def writer_input(selection: BriefingSelection) -> Dict[str, Any]:
    """The data block the instruction reads — facts only, no links, tags or engine numbers: the model writes
    the prose, and everything it must not alter is added by the renderer afterwards."""
    def story(item: BriefingItem) -> Dict[str, str]:
        return {'headline': item.headline, 'facts': item.facts[:_FACTS_CHARS]}
    return {'top': [story(item) for item in selection.top],
            'more': [{'headline': item.headline, 'facts': item.facts[:_MORE_CHARS]} for item in selection.more],
            'tech': [story(item) for item in selection.tech],
            'tech_more': [{'headline': item.headline, 'facts': item.facts[:_MORE_CHARS]} for item in selection.tech_more],
            'week_ahead_fresh': selection.week_ahead_fresh,
            'week_ahead': [{'item': entry.headline, 'facts': entry.facts[:_WEEK_AHEAD_CHARS],
                            'follow_ups': [{'source': follow.source, 'text': follow.text}
                                           for follow in entry.follow_ups]}
                           for entry in selection.week_ahead]}


class BriefingWriter:
    """Writes one issue's prose with the briefing's instruction and model."""

    def __init__(self, provider: AbstractLLMProvider, prompts: PromptBuilder, config: BriefingConfig,
                 price: Optional[ModelPrice]) -> None:
        self._provider = provider
        self._prompts = prompts
        self._config = config
        self._price = price
        # Resolved once: a missing template fails at assembly, not on the morning of an issue.
        self._prompt_hash = prompts.metadata(config.prompt_name, str(config.prompt_version)).content_hash

    @property
    def prompt_hash(self) -> str:
        return self._prompt_hash

    def write(self, selection: BriefingSelection, issue_date: str) -> WrittenBriefing:
        config = self._config
        prompt = self._prompts.render(
            config.prompt_name, str(config.prompt_version), title=config.title, max_words=config.max_words,
            issue_date=issue_date, data=json.dumps(writer_input(selection), ensure_ascii=False))
        completion = self._provider.complete_structured(prompt, BriefingText.model_json_schema())
        try:
            text = BriefingText(**completion.data)
        except ValidationError as exc:
            raise LLMError(f'briefing: answer does not match the schema ({exc.error_count()} errors)') from exc
        # The renderer pairs written items with chosen ones by position; a short answer would pin a text to the
        # wrong story's source, tag and link.
        written = (len(text.top), len(text.more), len(text.tech), len(text.tech_more))
        chosen = (len(selection.top), len(selection.more), len(selection.tech), len(selection.tech_more))
        if written != chosen:
            raise LLMError(f'briefing: answer has {written[0]} top, {written[1]} more, {written[2]} tech and '
                           f'{written[3]} small tech items for {chosen[0]}, {chosen[1]}, {chosen[2]} and {chosen[3]} '
                           'chosen')
        usage = completion.usage
        usd = (round(usage.prompt_tokens / 1000 * self._price.input_per_1k
                     + usage.completion_tokens / 1000 * self._price.output_per_1k, 6)
               if self._price is not None else None)
        return WrittenBriefing(text=text, prompt_tokens=usage.prompt_tokens,
                               completion_tokens=usage.completion_tokens, usd=usd, served_model=completion.model)
