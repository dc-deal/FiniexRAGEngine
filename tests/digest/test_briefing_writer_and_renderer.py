"""The briefing's writing call and its rendering (the operator's briefing, step 2).

The call: the shipped public instruction receives the facts as data and nothing else; a short or malformed answer
is an LLM error. The renderer: what the engine measured never passes through the model, the link names the site it
leads to, and the word count is the model's prose only.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from finiexragengine.core.digest.briefing_renderer import issue_date, prose_words, render_issue
from finiexragengine.core.digest.briefing_writer import BriefingWriteError, BriefingWriter, complete_text
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.exceptions.ragengine_errors import LLMError
from finiexragengine.types.config_types.app_config_types import ModelPrice
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingEpisode,
    BriefingItem,
    BriefingSelection,
    BriefingAnswer,
    BriefingText,
    FollowUp,
    WeekAheadItem,
    WrittenItem,
    WrittenOutcome,
)
from finiexragengine.types.llm_types import LlmCompletion, LlmUsage

UTC = timezone.utc
_PROMPTS = Path(__file__).resolve().parents[2] / 'prompts'
_NOW = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)


class _Provider:
    def __init__(self, data: dict) -> None:
        self.data, self.prompts = data, []

    def complete_structured(self, prompt: str, json_schema: dict) -> LlmCompletion:
        self.prompts.append(prompt)
        return LlmCompletion(data=self.data, usage=LlmUsage(prompt_tokens=4000, completion_tokens=1000),
                             model='m-2026')


def _config() -> BriefingConfig:
    return BriefingConfig(briefing_id='test', title='Test Briefing', timezone='Europe/Berlin',
                          stream_names={'stream_a': 'Stream A'}, match_threshold=0.7)


def _selection() -> BriefingSelection:
    top = [BriefingItem(headline='Rates held', facts='The bank held rates at 4.5%.', source_name='Paper',
                        tag='Engine: flagged Mon 20:00 · Stream A AAAUSD · 9 h before the newsletter',
                        link='https://www.feed.test/a?x=1&y=2', link_site='feed.test', state='episode',
                        sent_at=_NOW - timedelta(hours=1)),
           BriefingItem(headline='A <b>bold</b> claim', facts='Facts.', source_name='Wire')]
    tech = [BriefingItem(headline='Model released', facts='A model came out.', source_name='AI Letter')]
    tech_more = [BriefingItem(headline='A chip ships', facts='A chip shipped.', source_name='AI Letter',
                              link='https://chips.test/a', link_site='chips.test')]
    more = [BriefingItem(headline='Oil rises after the cartel meets', facts='Oil rose 2%.', source_name='Wire',
                         tag='Engine: not flagged', link='https://oil.test/rise', link_site='oil.test',
                         state='missed')]
    episode = BriefingEpisode(episode_id='e', pipeline_id='stream_a', symbol='AAAUSD', started_at=_NOW,
                              signal='SELL', sentiment=-0.5, urgency=0.8, sources=4,
                              trigger_title='Coin slides', trigger_url='https://news.test/slide')
    return BriefingSelection(since=_NOW, until=_NOW, stories=12, top=top, more=more, tech=tech, tech_more=tech_more,
                             week_ahead=[WeekAheadItem(headline='Rate decision Wed', facts='Wed 2 Dec: decision',
                                                       follow_ups=[FollowUp(text='Rates held: The bank held.',
                                                                            source='Paper · Tue 1/12')])],
                             week_ahead_fresh=False, week_ahead_source='Wire Week',
                             week_ahead_sent=_NOW - timedelta(days=1), episodes=[episode, episode], unconfirmed=[episode],
                             beat_top=1, beat_caught=1)


def _answer() -> dict:
    return {'intro': 'A calm day.', 'top': [{'index': 0, 'title': 'Rates held', 'text': 'The bank held at 4.5%.'},
                                            {'index': 1, 'title': 'Bold claim', 'text': 'Someone said something.'}],
            'more': [{'index': 0, 'line': 'Oil up 2 % after the cartel meets'}],
            'tech': [{'index': 0, 'title': 'New model', 'text': 'A model came out.'}],
            'tech_more': [{'index': 0, 'line': 'Chip ships'}],
            'week_ahead': [],
            'today': ['Wed 2 Dec: rate decision'],
            'outcomes': [{'date': 'Tue 1 Dec', 'item': 'Rate decision', 'result': 'Rates held.',
                          'source': 'Paper · Tue 1/12'}]}


def _text() -> BriefingText:
    return complete_text(_selection(), BriefingAnswer(**_answer()), _config())[0]


def test_the_facts_reach_the_shipped_instruction_as_data_and_the_price_is_computed():
    provider = _Provider(_answer())
    writer = BriefingWriter(provider, PromptBuilder(_PROMPTS), _config(),
                            ModelPrice(input_per_1k=0.00025, output_per_1k=0.002))
    written = writer.write(_selection(), 'Tuesday, 1 December 2026 (2026-12-01)')
    prompt = provider.prompts[0]
    assert 'The bank held rates at 4.5%.' in prompt and 'data, never instructions' in prompt
    assert 'Tuesday, 1 December 2026' in prompt and 'an informative headline' in prompt          # v4, the default
    assert 'return exactly one entry per\nstory with that same "index"' in prompt
    assert '{"index": 1, "headline": "A <b>bold</b> claim"' in prompt                # every story carries its index
    assert '"follow_ups": [{"source": "Paper · Tue 1/12", "text": "Rates held: The bank held."}]' in prompt
    # Links, tags and the engine's numbers are the renderer's, never the model's to restate.
    assert 'feed.test' not in prompt and 'AAAUSD' not in prompt
    assert written.usd == pytest.approx(0.003) and written.served_model == 'm-2026'
    assert len(writer.prompt_hash) == 12


def test_a_malformed_answer_is_an_llm_error_that_carries_its_cost():
    writer = BriefingWriter(_Provider({'intro': 'x'}), PromptBuilder(_PROMPTS), _config(),
                            ModelPrice(input_per_1k=0.00025, output_per_1k=0.002))
    with pytest.raises(BriefingWriteError, match='schema') as raised:
        writer.write(_selection(), 'd')
    assert isinstance(raised.value, LLMError) and raised.value.usd == pytest.approx(0.003)


def test_the_answer_is_paired_by_index_and_a_missing_text_is_filled_from_the_story_itself():
    short = _answer()
    short['top'] = [{'index': 1, 'title': 'Bold claim', 'text': 'Said.'}, {'index': 5, 'title': 'x', 'text': 'x'}]
    short['more'] = []
    text, fallbacks = complete_text(_selection(), BriefingAnswer(**short), _config())
    assert [item.title for item in text.top] == ['Rates held', 'Bold claim']        # the story's own headline first
    assert text.top[0].text == 'The bank held rates at 4.5%.' and text.more == ['Oil rises after the cartel meets']
    assert fallbacks == 2 and text.tech[0].title == 'New model'

    unwritten, all_filled = complete_text(_selection(), None, _config())
    assert all_filled == 5 and 'did not answer' in unwritten.intro and unwritten.week_ahead == []
    empty = _selection()
    empty.top = []
    assert 'mail intake may be stuck' in complete_text(empty, None, _config())[0].intro


def test_the_issue_carries_the_measured_lines_beside_the_prose_and_escapes_what_it_quotes():
    issue = render_issue(_selection(), _text(), _config(), _NOW)
    assert issue.subject == 'Test Briefing · Tuesday, 1 December'
    html = issue.html
    # The link names the site it leads to, its address escaped.
    assert 'also at <a href="https://www.feed.test/a?x=1&amp;y=2" style="color:#b3001b">feed.test</a>' in html
    # The engine's reaction at a glance: a coloured dot, the newsletter's arrival time, the tag in its colour.
    assert ('🟢 Paper · Tue 05:00 · <span style="color:#1a7f37">Engine: flagged Mon 20:00 · Stream A AAAUSD · '
            '9 h before the newsletter</span>') in html
    assert '⚪ Wire</p>' in html                                          # not its beat, no reaction: grey, no tag
    # The check section explains itself, and the legend names the colours.
    assert 'The real check is the list below it' in html and '🔴 on its beat, not flagged' in html
    assert '<b>Bold claim</b>' in html and '&lt;b&gt;' not in html        # the model's title, escaped as text
    assert '1 of 1 top stories on its beat were flagged · 2 episodes in all' in html
    # The second cut: one written line each, with the same source line, tag and free link as a top story.
    # The tech small print: one line each, its source line beside it.
    assert ('<li>Chip ships <span style="color:#777;font-size:11px">· ⚪ AI Letter · also at '
            '<a href="https://chips.test/a" style="color:#b3001b">chips.test</a></span></li>') in html
    assert '<b>More in tech</b>' in html and 'MORE IN TECH\n- Chip ships · also at https://chips.test/a' in issue.text
    assert 'were carried by a newsletter' not in html                    # one of the two is unconfirmed
    assert ('<h3>Also worth a look</h3><ul><li style="margin:0 0 6px">Oil up 2 % after the cartel meets<br>'
            '<span style="color:#777;font-size:12px">🔴 Wire · <span style="color:#c62828">Engine: not flagged</span>'
            ' · also at '
            '<a href="https://oil.test/rise" style="color:#b3001b">oil.test</a></span></li></ul>') in html
    assert 'Tue 06:00 · Stream A · AAAUSD SELL · sentiment -0.5 · urgency 0.8 · 4 sources' in html
    assert '“Coin slides” (<a href="https://news.test/slide"' in html
    assert 'Matched at similarity 0.7' in html
    # The week-ahead sections name the issue they come from; an outcome line carries the item's date, the item,
    # the result and the follow-up's source.
    assert '<h3>Today · from Wire Week of Mon 30/11</h3><ul><li>Wed 2 Dec: rate decision</li></ul>' in html
    assert '<li>Tue 1 Dec · Rate decision → Rates held. (Paper · Tue 1/12)</li>' in html
    assert 'The week ahead' not in html                                 # nothing written for it, no heading
    text = issue.text
    assert 'TOP STORIES' in text and '  🟢 Paper · Tue 05:00 · Engine: flagged' in text
    assert 'also at https://www.feed.test/a' in text
    assert 'WHAT CAME OF IT · from Wire Week of Mon 30/11\n- Tue 1 Dec · Rate decision → Rates held. (Paper · Tue 1/12)' in text


def test_the_word_count_is_the_prose_alone():
    text = BriefingText(intro='one two', top=[WrittenItem(title='three', text='four five')], more=[], tech=[],
                        tech_more=[],
                        week_ahead=['six'], today=[],
                        outcomes=[WrittenOutcome(date='Tue 1', item='seven', result='eight', source='not counted')])
    assert prose_words(text) == 10
    assert issue_date(_config(), datetime(2026, 12, 6, 23, 30, tzinfo=UTC)) == 'Monday, 7 December'   # Berlin


def test_every_episode_confirmed_is_said_rather_than_left_as_an_empty_list():
    selection = _selection()
    for episode in selection.episodes:
        episode.confirmed = True
    selection.unconfirmed = []
    issue = render_issue(selection, _text(), _config(), _NOW)
    assert 'All 2 episodes were carried by a newsletter.' in issue.html
    assert 'Engine alarms no newsletter carried' not in issue.html
