"""OpenAI-backed research provider: the Responses API with its built-in web search."""
import logging
from typing import TYPE_CHECKING, Any, Dict, Optional, Sequence

from openai import APITimeoutError, OpenAI, OpenAIError

from finiexragengine.core.llm.abstract_research_provider import AbstractResearchProvider
from finiexragengine.core.llm.model_profiles import ModelProfiles
from finiexragengine.core.llm.openai_call_runner import OpenAICallRunner
from finiexragengine.core.llm.openai_quota import is_quota_exceeded
from finiexragengine.exceptions.ragengine_errors import BudgetExceededError, LLMApiError, LLMTimeoutError
from finiexragengine.types.config_types.app_config_types import LlmConfig, ModelPrice
from finiexragengine.types.llm_types import AttemptOutcome, LlmUsage, ResearchAnswer, ResearchCitation

if TYPE_CHECKING:
    from finiexragengine.core.observability.budget_guard import BudgetGuard
    from finiexragengine.core.observability.cost_recorder import CostRecorder

logger = logging.getLogger(__name__)


def read_response(response: Any) -> ResearchAnswer:
    """The parts of a Responses API answer the engine keeps: the output text, its `url_citation` annotations, and
    the number of `web_search_call` items — each one a billed search, whatever `max_tool_calls` asked for (the cap
    was measured not to hold: three searches under a cap of two)."""
    text, citations, searches = '', [], 0
    for item in getattr(response, 'output', None) or []:
        kind = getattr(item, 'type', '')
        if kind == 'web_search_call':
            searches += 1
        elif kind == 'message':
            for part in getattr(item, 'content', None) or []:
                if getattr(part, 'type', '') != 'output_text':
                    continue
                offset = len(text)
                text += part.text or ''
                for note in getattr(part, 'annotations', None) or []:
                    if getattr(note, 'type', '') == 'url_citation':
                        citations.append(ResearchCitation(url=note.url or '', title=note.title or '',
                                                          start=offset + note.start_index,
                                                          end=offset + note.end_index))
    raw = getattr(response, 'usage', None)
    usage = LlmUsage(prompt_tokens=getattr(raw, 'input_tokens', 0) or 0,
                     completion_tokens=getattr(raw, 'output_tokens', 0) or 0)
    return ResearchAnswer(text=text, citations=citations, searches=searches, usage=usage,
                          model=getattr(response, 'model', '') or '')


class OpenAIResearchProvider(AbstractResearchProvider):
    """One researched answer per call through the Responses API and its `web_search` tool.

    The call mechanics are the chat provider's: no SDK retries (`OpenAICallRunner` runs and records the attempts),
    the model family's timeout, the budget guard before the call and on a quota answer. What differs is the bill: a
    search costs a fixed fee per call (`per_1k_calls` per thousand) on top of the tokens, and the search results the
    model read come back as input tokens at the model's own rate — measured at 17–19k input tokens for a topic.
    Both land in the cost log as one row of the answering attempt.
    """

    def __init__(self, config: LlmConfig, model: str, *, max_searches: int, context_size: str,
                 per_1k_calls: float, price: Optional[ModelPrice],
                 blocked_domains: Sequence[str] = (), client: Optional[OpenAI] = None,
                 cost_recorder: Optional['CostRecorder'] = None, section: str = 'research',
                 pipeline_id: Optional[str] = None, budget_guard: Optional['BudgetGuard'] = None) -> None:
        self._config = config
        self._model = model
        self._max_searches = max_searches
        self._context_size = context_size
        self._per_call = per_1k_calls / 1000.0
        self._price = price
        self._blocked = list(blocked_domains)
        self._client = client
        self._cost_recorder = cost_recorder
        self._section = section
        self._pipeline_id = pipeline_id
        self._budget_guard = budget_guard
        profile = ModelProfiles().resolve(model)
        timeout = (profile.call_timeout_seconds if profile.call_timeout_seconds is not None
                   else float(config.timeout_seconds))
        self._runner = OpenAICallRunner(f'[RESEARCH] {pipeline_id or section} · {model}', config.max_retries,
                                        timeout, on_failed_attempt=self._record_failed_attempt)

    def _get_client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(base_url=self._config.base_url, max_retries=0)
        return self._client

    def _record_failed_attempt(self, attempt: int, outcome: AttemptOutcome, duration_ms: float) -> None:
        """One row for an attempt that did not answer — spend unknown, so NULL."""
        if self._cost_recorder is not None:
            self._cost_recorder.record(self._section, self._model, None, None, self._pipeline_id,
                                       duration_ms=duration_ms, attempt=attempt, outcome=outcome)

    def _tool(self) -> Dict[str, Any]:
        tool: Dict[str, Any] = {'type': 'web_search', 'search_context_size': self._context_size}
        if self._blocked:
            tool['filters'] = {'blocked_domains': list(self._blocked)}
        return tool

    def research(self, prompt: str) -> ResearchAnswer:
        if self._budget_guard is not None and not self._budget_guard.should_attempt():
            raise BudgetExceededError('LLM paid work suspended — provider quota reached')
        client = self._get_client()
        request: Dict[str, Any] = {'model': self._model, 'input': prompt, 'tools': [self._tool()],
                                   'max_tool_calls': self._max_searches}
        try:
            answered = self._runner.run(lambda timeout: client.responses.create(timeout=timeout, **request))
        except APITimeoutError as exc:
            raise LLMTimeoutError(f'research call timed out: {exc}') from exc
        except OpenAIError as exc:
            if self._budget_guard is not None and is_quota_exceeded(exc):
                self._budget_guard.on_quota_error(reason=getattr(exc, 'code', None) or 'quota')
                raise BudgetExceededError(f'LLM paid work suspended — provider quota reached: {exc}') from exc
            raise LLMApiError(f'research backend error: {exc}') from exc
        answer = read_response(answered.value)
        fee = answer.searches * self._per_call
        tokens = (answer.usage.prompt_tokens / 1000.0 * self._price.input_per_1k
                  + answer.usage.completion_tokens / 1000.0 * self._price.output_per_1k) if self._price else 0.0
        answer.usd = round(tokens + fee, 6)
        if self._cost_recorder is not None:
            # The searches' fee travels in the same row as the tokens: one answer, one cost.
            self._cost_recorder.record(self._section, self._model, answer.usage.prompt_tokens,
                                       answer.usage.completion_tokens, self._pipeline_id,
                                       duration_ms=answered.duration_ms, model_snapshot=answer.model,
                                       attempt=answered.attempt, outcome='ok', extra_usd=fee)
        if self._budget_guard is not None:
            self._budget_guard.record_spend(answer.usd)
        logger.info('[RESEARCH] %s · %d searches · %d citations · $%.4f', self._pipeline_id or self._section,
                    answer.searches, len(answer.citations), answer.usd)
        return answer
