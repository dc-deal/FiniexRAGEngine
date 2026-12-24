"""The research provider — one Responses API call with the web search tool: the request, the answer's text and
citations, the searches counted as they ran, and the cost of tokens plus searches. A fake client, no budget."""
from types import SimpleNamespace
from typing import List, Optional

import pytest

from finiexragengine.core.llm.openai_research_provider import OpenAIResearchProvider, read_response
from finiexragengine.exceptions.ragengine_errors import BudgetExceededError
from finiexragengine.types.config_types.app_config_types import LlmConfig, ModelPrice


def _citation(url: str, title: str, start: int, end: int) -> SimpleNamespace:
    return SimpleNamespace(type='url_citation', url=url, title=title, start_index=start, end_index=end)


_TEXT = 'By Monday, a critic called it overdue. ([news.test](https://news.test/a?utm_source=openai))'


def _response() -> SimpleNamespace:
    search = SimpleNamespace(type='web_search_call', action=SimpleNamespace(type='search', query='q'))
    part = SimpleNamespace(type='output_text', text=_TEXT,
                           annotations=[_citation('https://news.test/a?utm_source=openai', 'A', 39, len(_TEXT))])
    message = SimpleNamespace(type='message', content=[part])
    return SimpleNamespace(output=[search, search, search, message], model='model-snapshot',
                           usage=SimpleNamespace(input_tokens=18000, output_tokens=400))


class _Responses:
    def __init__(self) -> None:
        self.requests: List[dict] = []

    def create(self, **request: object) -> SimpleNamespace:
        self.requests.append(request)
        return _response()


class _Recorder:
    def __init__(self) -> None:
        self.rows: List[dict] = []

    def record(self, section, model, prompt_tokens, completion_tokens=0, pipeline_id=None, duration_ms=None,
               model_snapshot=None, attempt=None, outcome='ok', extra_usd: float = 0.0) -> float:
        self.rows.append({'section': section, 'model': model, 'prompt': prompt_tokens, 'extra': extra_usd,
                          'snapshot': model_snapshot, 'outcome': outcome})
        return 0.0


class _Guard:
    def __init__(self, allow: bool) -> None:
        self.allow, self.spent = allow, 0.0

    def should_attempt(self) -> bool:
        return self.allow

    def record_spend(self, usd: float) -> None:
        self.spent += usd


def _provider(responses: _Responses, recorder: Optional[_Recorder] = None, guard: Optional[_Guard] = None,
              blocked: tuple = ()) -> OpenAIResearchProvider:
    client = SimpleNamespace(responses=responses)
    return OpenAIResearchProvider(LlmConfig(), 'research-model', max_searches=2, context_size='low',
                                  per_1k_calls=10.0, price=ModelPrice(input_per_1k=0.002, output_per_1k=0.01),
                                  blocked_domains=blocked, client=client, cost_recorder=recorder,
                                  section='briefing_research', pipeline_id='week', budget_guard=guard)


def test_one_call_with_the_web_search_tool_and_the_cost_of_its_tokens_and_every_search_that_ran():
    responses, recorder, guard = _Responses(), _Recorder(), _Guard(True)
    answer = _provider(responses, recorder, guard).research('What became of it?')
    request = responses.requests[0]
    assert request['model'] == 'research-model' and request['input'] == 'What became of it?'
    assert request['tools'] == [{'type': 'web_search', 'search_context_size': 'low'}]
    assert request['max_tool_calls'] == 2 and 'temperature' not in request
    # Three searches ran under a cap of two: all three are billed and counted.
    assert answer.searches == 3 and answer.model == 'model-snapshot'
    assert answer.text == _TEXT and answer.citations[0].url.startswith('https://news.test/a')
    assert (answer.citations[0].start, answer.citations[0].end) == (39, len(_TEXT))
    assert answer.usd == pytest.approx(18 * 0.002 + 0.4 * 0.01 + 0.03)
    assert recorder.rows == [{'section': 'briefing_research', 'model': 'research-model', 'prompt': 18000,
                              'extra': pytest.approx(0.03), 'snapshot': 'model-snapshot', 'outcome': 'ok'}]
    assert guard.spent == pytest.approx(answer.usd)


def test_a_blocked_domain_filters_the_search_and_a_suspended_budget_refuses_before_the_call():
    responses = _Responses()
    _provider(responses, blocked=('spam.test',)).research('q')
    assert responses.requests[0]['tools'][0]['filters'] == {'blocked_domains': ['spam.test']}
    refused = _Responses()
    with pytest.raises(BudgetExceededError):
        _provider(refused, guard=_Guard(False)).research('q')
    assert refused.requests == []


def test_an_answer_with_two_text_parts_keeps_each_citation_on_its_own_offset():
    first = SimpleNamespace(type='output_text', text='One. ', annotations=[])
    second = SimpleNamespace(type='output_text', text='Two.', annotations=[_citation('https://b.test', 'B', 0, 4)])
    response = SimpleNamespace(output=[SimpleNamespace(type='message', content=[first, second])], model='m',
                               usage=None)
    answer = read_response(response)
    assert answer.text == 'One. Two.' and (answer.citations[0].start, answer.citations[0].end) == (5, 9)
    assert answer.searches == 0 and answer.usage.prompt_tokens == 0
