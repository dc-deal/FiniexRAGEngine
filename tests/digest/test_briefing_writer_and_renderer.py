"""The briefing's writing call and its rendering (the operator's briefing, step 2).

The call: the shipped public instruction receives the facts as data and nothing else; a short or malformed answer
is an LLM error. The renderer: what the engine measured never passes through the model, the link names the site it
leads to, and the word count is the model's prose only.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from finiexragengine.core.digest.briefing_renderer import credit_name, issue_date, prose_words, render_issue
from finiexragengine.core.digest.briefing_writer import (
    BriefingWriteError,
    BriefingWriter,
    answer_shape,
    clip_sentences,
    complete_text,
)
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.exceptions.ragengine_errors import LLMError
from finiexragengine.types.config_types.app_config_types import ModelPrice
from finiexragengine.types.config_types.briefing_types import BriefingConfig, BriefingPersonaConfig
from finiexragengine.types.digest_types import (
    CoBriefingAnswer,
    CoMarkedBriefingAnswer,
    CoWindow,
    BriefingEpisode,
    BriefingItem,
    BriefingSelection,
    BriefingAnswer,
    BriefingText,
    FollowUp,
    ImageSubject,
    InlineImage,
    MarkedBriefingAnswer,
    MascotPicture,
    MascotShown,
    PersonaBriefingAnswer,
    PersonaMarkedBriefingAnswer,
    StoryImage,
    StoryTile,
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
        self.data, self.prompts, self.schemas = data, [], []

    def complete_structured(self, prompt: str, json_schema: dict) -> LlmCompletion:
        self.prompts.append(prompt)
        self.schemas.append(json_schema)
        return LlmCompletion(data=self.data, usage=LlmUsage(prompt_tokens=4000, completion_tokens=1000),
                             model='m-2026')


def _config() -> BriefingConfig:
    return BriefingConfig(briefing_id='test', title='Test Briefing', timezone='Europe/Berlin',
                          stream_names={'stream_a': 'Stream A'}, match_threshold=0.7)


def _selection() -> BriefingSelection:
    top = [BriefingItem(headline='Rates held', facts='The bank held rates at 4.5%.', source_name='Paper',
                        tag='Engine: flagged Mon 20:00 · Stream A AAAUSD · 9 h before the newsletter',
                        link='https://www.feed.test/a?x=1&y=2', link_site='feed.test', state='episode',
                        sent_at=_NOW - timedelta(hours=1), context=['A feed reports the bank held for a third time.']),
           BriefingItem(headline='A <b>bold</b> claim', facts='Facts.', source_name='Wire')]
    tech = [BriefingItem(headline='Model released', facts='A model came out.', source_name='AI Letter')]
    tech_more = [BriefingItem(headline='A chip ships', facts='A chip shipped.', source_name='AI Letter',
                              link='https://chips.test/a', link_site='chips.test')]
    more = [BriefingItem(headline='Oil rises after the cartel meets', facts='Oil rose 2%.', source_name='Wire',
                         tag='Engine: not flagged', link='https://oil.test/rise', link_site='oil.test',
                         state='missed')]
    episode = BriefingEpisode(episode_id='e', pipeline_id='stream_a', symbol='AAAUSD', started_at=_NOW,
                              signal='SELL', sentiment=-0.5, urgency=0.8, sources=4,
                              trigger_title='Coin slides', trigger_url='https://news.test/slide',
                              trigger_summary='The coin slid 4% in an hour.')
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
            'feeds': [{'index': 0, 'title': 'Coin slides on a quiet day', 'text': 'The coin slid.\n\nNothing else moved.'}],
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
    assert 'Tuesday, 1 December 2026' in prompt and 'an informative headline' in prompt          # v5, the default
    assert 'with that same "index"' in prompt and 'at most 120 words' in prompt
    # More material than the extract: the matched feed articles' summaries, and the alarms' trigger articles.
    assert '"context": ["A feed reports the bank held for a third time."]' in prompt
    assert '"feeds": [{"index": 0, "headline": "Coin slides", "facts": "The coin slid 4% in an hour."}]' in prompt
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
    assert all_filled == 6 and 'did not answer' in unwritten.intro and unwritten.week_ahead == []
    assert (unwritten.feeds[0].title, unwritten.feeds[0].text) == ('Coin slides', 'The coin slid 4% in an hour.')
    empty = _selection()
    empty.top = []
    assert 'mail intake may be stuck' in complete_text(empty, None, _config())[0].intro


def test_the_issue_carries_the_measured_lines_beside_the_prose_and_escapes_what_it_quotes():
    issue = render_issue(_selection(), _text(), _config(), _NOW)
    assert issue.subject == 'Test Briefing · Tuesday, 1 December'
    html = issue.html
    # Sober: a sans-serif system font, no emojis, no colour dots; colour only on a missed story's tag.
    assert "font-family:'Segoe UI',Helvetica,Arial,sans-serif" in html
    assert not any(mark in html for mark in ('\U0001F7E2', '\U0001F7E1', '\U0001F534', '\u26AA', '\U0001F525'))
    assert ('Paper · Tue 05:00 · Engine: flagged Mon 20:00 · Stream A AAAUSD · 9 h before the newsletter · also at '
            '<a href="https://www.feed.test/a?x=1&amp;y=2" class="fx-link" style="color:#555555">feed.test</a>') in html
    assert '<span class="fx-missed" style="color:#a33333">Engine: not flagged</span>' in html   # the missed one
    assert 'font-size:12px;color:#777777">Wire</p>' in html                           # no tag, no link: the source
    assert '>Bold claim</p>' in html and '&lt;b&gt;' not in html                      # the model's title, as text
    # A hairline between the two top stories; none after a section's last story (tech and feeds hold one each).
    assert html.count('class="fx-divider"') == 1
    assert ('Paper · Tue 05:00 · Engine: flagged' in html.split('class="fx-divider"')[0]
            and '>Bold claim</p>' in html.split('class="fx-divider"')[1])
    # The tech small print: one line each, its source line beside it.
    assert ('<li>Chip ships <span class="fx-note" style="font-size:11px;color:#888888">· AI Letter · also at '
            '<a href="https://chips.test/a" class="fx-link" style="color:#555555">chips.test</a></span></li>') in html
    # From the feeds: the alarm as a story, its paragraphs kept, the alarm's numbers and link from the selection.
    assert '>From the feeds</h2>' in html and 'no newsletter carried them' in html
    assert ('<p class="fx-text" style="margin:0 0 8px;color:#1f1f1f">The coin slid.</p>'
            '<p class="fx-text" style="margin:0 0 8px;color:#1f1f1f">Nothing else moved.</p>') in html
    assert ('Engine: flagged Tue 06:00 · Stream A · AAAUSD SELL · sentiment -0.5 · urgency 0.8 · 4 sources · '
            '<a href="https://news.test/slide" class="fx-link" style="color:#555555">news.test</a>') in html
    # The week-ahead sections name their issue; an outcome line carries date, item, result and source.
    assert '>Today · from Wire Week of Mon 30/11</h2>' in html
    assert '<li style="margin:0 0 4px">Wed 2 Dec: rate decision</li>' in html
    assert '<li style="margin:0 0 4px">Tue 1 Dec · Rate decision → Rates held. (Paper · Tue 1/12)</li>' in html
    assert 'The week ahead' not in html and 'Matched at similarity 0.7' in html
    text = issue.text
    assert 'TOP STORIES' in text and '  Paper · Tue 05:00 · Engine: flagged' in text
    assert 'also at https://www.feed.test/a' in text and 'FROM THE FEEDS' in text
    assert 'WHAT CAME OF IT · from Wire Week of Mon 30/11\n- Tue 1 Dec · Rate decision → Rates held. (Paper · Tue 1/12)' in text


def test_the_word_count_is_the_prose_alone():
    text = BriefingText(intro='one two', top=[WrittenItem(title='three', text='four five')], more=[], tech=[],
                        tech_more=[],
                        week_ahead=['six'], today=[],
                        outcomes=[WrittenOutcome(date='Tue 1', item='seven', result='eight', source='not counted')])
    assert prose_words(text) == 10
    assert issue_date(_config(), datetime(2026, 12, 6, 23, 30, tzinfo=UTC)) == 'Monday, 7 December'   # Berlin


def test_a_day_without_an_unconfirmed_alarm_has_no_feeds_section():
    selection = _selection()
    selection.unconfirmed = []
    text = complete_text(selection, BriefingAnswer(**_answer()), _config())[0]
    issue = render_issue(selection, text, _config(), _NOW)
    assert text.feeds == [] and 'From the feeds' not in issue.html


def test_an_alarm_whose_article_had_no_summary_keeps_its_title_and_loses_the_filler_text():
    """14 December: an alarm with nothing but a headline came back as '… carries the report.' The model had nothing
    to tell; the title and its image subjects stay, the text goes."""
    selection = _selection()
    selection.unconfirmed = [selection.unconfirmed[0].__class__(**{**selection.unconfirmed[0].__dict__,
                                                                   'trigger_summary': ''})]
    answer = _marked_answer()
    answer['feeds'] = [{'index': 0, 'title': 'Coin slides', 'text': 'A report carries the report.',
                        'bold': 'carries the report', 'images': [{'kind': 'symbol', 'name': 'Coin'}]}]
    text, fallbacks = complete_text(selection, MarkedBriefingAnswer(**answer), _marked_config())
    assert (text.feeds[0].title, text.feeds[0].text, text.feeds[0].bold) == ('Coin slides', '', '')
    assert text.feeds[0].images == [ImageSubject(kind='symbol', name='Coin')] and fallbacks == 0
    issue = render_issue(selection, text, _marked_config(), _NOW)
    assert 'carries the report' not in issue.html and 'Coin slides' in issue.html


def test_the_theme_follows_the_client_by_default_and_can_be_fixed_dark_or_light():
    """`auto` declares both schemes and recolours under `prefers-color-scheme: dark`, and again under Outlook.com's
    forced-dark markers; `dark` writes the dark palette into the mail, which every client shows; `light` stays light."""
    auto = render_issue(_selection(), _text(), _config(), _NOW).html
    assert '<meta name="color-scheme" content="light dark">' in auto
    assert '@media (prefers-color-scheme: dark){.fx-root{background:#1c1c1c !important;color:#e8e8e8 !important}' in auto
    assert '[data-ogsc] .fx-text{color:#e8e8e8 !important}' in auto and 'color-scheme:light dark' in auto
    assert 'background:#ffffff' in auto                       # its own background, so a client's recolouring is predictable

    dark_config = _config()
    dark_config.theme = 'dark'
    dark = render_issue(_selection(), _text(), dark_config, _NOW).html
    assert '<meta name="color-scheme" content="dark">' in dark and '@media' not in dark
    assert 'color:#e8e8e8;background:#1c1c1c' in dark and 'class="fx-missed" style="color:#ff8f8f"' in dark
    assert 'border-top:1px solid #3a3a3a' in dark and '.fx-divider{border-color:#3a3a3a !important}' in auto
    assert '.fx-hairline{border-color:#858585 !important}' in auto            # the persona's byline
    assert '#1f1f1f' not in dark                              # no light colour left inline

    light_config = _config()
    light_config.theme = 'light'
    light = render_issue(_selection(), _text(), light_config, _NOW).html
    assert '<meta name="color-scheme" content="light">' in light and '@media' not in light


def _marked_answer() -> dict:
    answer = _answer()
    answer['top'] = [{'index': 0, 'title': 'Rates held', 'text': 'Rates & bonds: the bank held at 4.5%. It held again.',
                      'bold': 'the bank held at 4.5%', 'images': [{'kind': 'company', 'name': 'Example Bank'}]},
                     {'index': 1, 'title': 'Bold claim', 'text': 'Someone said something.', 'bold': 'not in the text',
                      'images': []}]
    answer['tech'] = [{'index': 0, 'title': 'New model', 'text': 'A model came out.', 'bold': '', 'images': []}]
    answer['feeds'] = [{'index': 0, 'title': 'Coin slides', 'text': 'The coin slid.', 'bold': 'The coin slid',
                        'images': [{'kind': 'symbol', 'name': 'Coin'}]}]
    return answer


def _marked_config() -> BriefingConfig:
    config = _config()
    config.markup, config.prompt_version = True, 6
    return config


def test_the_markup_is_asked_for_only_with_markup_and_paired_by_index():
    """An instruction meets the bold and image fields only when it explains them: v6, with `markup` on."""
    plain = _Provider(_answer())
    BriefingWriter(plain, PromptBuilder(_PROMPTS), _config(), None).write(_selection(), 'd')
    assert 'MarkedItem' not in json.dumps(plain.schemas[0]) and 'also carries' not in plain.prompts[0]

    marked = _Provider(_marked_answer())
    written = BriefingWriter(marked, PromptBuilder(_PROMPTS), _marked_config(), None).write(_selection(), 'd')
    assert 'MarkedItem' in json.dumps(marked.schemas[0])
    assert 'every entry of "top", "tech" and "feeds" also carries' in marked.prompts[0]
    assert isinstance(written.answer, MarkedBriefingAnswer)
    assert 'Name every kind that fits' not in marked.prompts[0]                  # v6
    newest = _Provider(_marked_answer())
    config = _marked_config()
    config.prompt_version = 7
    BriefingWriter(newest, PromptBuilder(_PROMPTS), config, None).write(_selection(), 'd')
    assert 'Name every kind that fits, not only the first' in newest.prompts[0]

    short = _marked_answer()
    short['top'] = short['top'][:1]
    text, fallbacks = complete_text(_selection(), MarkedBriefingAnswer(**short), _marked_config())
    assert text.top[0].bold == 'the bank held at 4.5%'
    assert text.top[0].images == [ImageSubject(kind='company', name='Example Bank')]
    assert (text.top[1].bold, text.top[1].images, fallbacks) == ('', [], 1)    # filled from its own headline: none


def test_the_bold_phrase_is_marked_once_where_the_text_has_it_never_in_a_title_or_the_plain_text():
    selection = _selection()
    text = complete_text(selection, MarkedBriefingAnswer(**_marked_answer()), _marked_config())[0]
    text.top[0] = text.top[0].model_copy(update={'title': 'Rates & bonds', 'bold': 'Rates & bonds'})
    issue = render_issue(selection, text, _marked_config(), _NOW)
    # Escaped like the text, so the ampersand still matches; only the first occurrence; the title stays plain.
    assert '<strong style="font-weight:700">Rates &amp; bonds</strong>: the bank held' in issue.html
    assert issue.html.count('<strong') == 2                              # top 0 and the feed; 'not in the text' none
    assert '>Rates &amp; bonds</p>' in issue.html                       # the title, unmarked
    assert '<strong' not in issue.text and '**' not in issue.text
    assert (issue.bold, issue.marked) == (2, 4)
    # Without markup a phrase marks nothing, even when the text carries one.
    assert '<strong' not in render_issue(selection, text, _config(), _NOW).html


def test_an_image_floats_right_of_its_story_travels_inside_the_mail_and_is_credited(tmp_path):
    tile = tmp_path / 'tile_Q1_abcd1234.png'
    tile.write_bytes(b'png-bytes')
    logo = StoryImage(kind='company', subject='Example Bank', item='Q1', commons='Example logo.svg',
                      licence='Public domain', artist='Someone', tile=tile, raw=tmp_path / 'raw_Q1.png')
    portrait = StoryImage(kind='person', subject='Jane Doe', item='Q3', commons='Jane Doe 2024.jpg',
                          licence='CC BY-SA 4.0', artist='A. Photographer', tile=tmp_path / 'tile_Q3_x_round.png',
                          raw=tmp_path / 'raw_Q3.jpg')
    split = tmp_path / 'split_abc.png'
    split.write_bytes(b'split-bytes')
    single = StoryTile(path=tile, width=96, height=52, alt='Example Bank', images=(logo,))
    pair = StoryTile(path=split, width=120, height=64, alt='Jane Doe / Example Bank', images=(portrait, logo))
    selection = _selection()
    text = complete_text(selection, MarkedBriefingAnswer(**_marked_answer()), _marked_config())[0]
    issue = render_issue(selection, text, _marked_config(), _NOW,
                         {('top', 0): single, ('tech', 0): single, ('feeds', 0): pair})
    html = issue.html
    tag = ('<img src="cid:tile_Q1_abcd1234@briefing" width="96" height="52" align="right" alt="Example Bank" '
           'style="float:right;margin:4px 0 6px 16px;border:0">')
    assert html.count(tag) == 2 and html.index(tag) < html.index('>Rates held</p>')      # before its title
    # A split tile in its own, larger size; the alt names both subjects.
    assert '<img src="cid:split_abc@briefing" width="120" height="64" align="right" alt="Jane Doe / Example Bank"' in html
    assert [image.cid for image in issue.images] == ['tile_Q1_abcd1234@briefing', 'split_abc@briefing']  # once each
    assert issue.images[0].data == b'png-bytes'
    # Each file credited once with its licence, though the logo shows in two tiles; a portrait with its author too.
    credits = 'Images: Wikimedia Commons — Example logo (Public domain); Jane Doe 2024 (CC BY-SA 4.0, A. Photographer)'
    assert html.count('Example logo (Public domain)') == 1 and credits in issue.text
    assert 'Images: Wikimedia Commons' not in render_issue(selection, text, _marked_config(), _NOW).html


def test_markup_with_an_instruction_that_does_not_explain_it_is_refused():
    with pytest.raises(ValueError, match='markup needs briefing v6'):
        BriefingConfig(briefing_id='x', markup=True, prompt_version=5)
    assert BriefingConfig(briefing_id='x', markup=True, prompt_version=6).image_sections == ['top', 'tech', 'feeds']
    with pytest.raises(ValueError, match='one line'):
        BriefingConfig(briefing_id='x', image_contact='https://example.org\r\nX-Injected: 1')
    # A deployment's own family keeps its own versions in step.
    assert BriefingConfig(briefing_id='x', markup=True, prompt_name='own_family', prompt_version=2).markup


# ── the persona ──────────────────────────────────────────────────────────────

def _persona_config(tmp_path: Path, **overrides: object) -> BriefingConfig:
    card = tmp_path / 'CARD.md'
    card.write_text('# Kit — character card\n\nA dry, exact machine that likes people.', encoding='utf-8')
    values = dict(briefing_id='test', title='Test Briefing', timezone='Europe/Berlin', prompt_version=10,
                  persona=BriefingPersonaConfig(enabled=True, name='Kit', card=str(card)))
    values.update(overrides)
    return BriefingConfig(**values)


def _persona_answer() -> dict:
    return {**_answer(), 'mood': 'calm', 'outro': 'And finally: the horse won.\n\nThe robot asked for a rematch.'}


def test_the_answer_shape_follows_the_switches_so_an_instruction_meets_only_the_fields_it_explains(tmp_path):
    assert answer_shape(_config()) is BriefingAnswer
    assert answer_shape(_marked_config()) is MarkedBriefingAnswer
    assert answer_shape(_persona_config(tmp_path)) is PersonaBriefingAnswer
    assert answer_shape(_persona_config(tmp_path, markup=True)) is PersonaMarkedBriefingAnswer


def test_written_as_a_persona_the_instruction_carries_the_card_and_the_answer_its_mood_and_outro(tmp_path):
    provider = _Provider(_persona_answer())
    written = BriefingWriter(provider, PromptBuilder(_PROMPTS), _persona_config(tmp_path), None).write(_selection(), 'd')
    prompt, schema = provider.prompts[0], json.dumps(provider.schemas[0])
    assert 'A dry, exact machine that likes people.' in prompt and 'described by this character card' in prompt
    assert '70 to 110 words' in prompt and 'each line starting\n  "- "' in prompt
    assert '"mood"' in schema and '"outro"' in schema and '"serious"' in schema
    assert isinstance(written.answer, PersonaBriefingAnswer) and written.answer.mood == 'calm'
    # v10 without a card reads as v9: no card, no mood, the short lead.
    plain = _Provider(_answer())
    config = _config()
    config.prompt_version = 10
    BriefingWriter(plain, PromptBuilder(_PROMPTS), config, None).write(_selection(), 'd')
    assert 'character card' not in plain.prompts[0] and 'mood' not in plain.prompts[0]
    assert 'a short lead of 2 to 4 sentences' in plain.prompts[0] and '"mood"' not in json.dumps(plain.schemas[0])
    # An emotion outside the closed list does not match the schema.
    wrong = _Provider({**_persona_answer(), 'mood': 'furious'})
    with pytest.raises(BriefingWriteError, match='schema'):
        BriefingWriter(wrong, PromptBuilder(_PROMPTS), _persona_config(tmp_path), None).write(_selection(), 'd')


def test_a_persona_needs_an_instruction_that_explains_it():
    with pytest.raises(ValueError, match='persona needs briefing v10'):
        BriefingConfig(briefing_id='x', prompt_version=9, persona=BriefingPersonaConfig(enabled=True))
    assert BriefingConfig(briefing_id='x', prompt_name='own_family', prompt_version=6,
                          persona=BriefingPersonaConfig(enabled=True)).persona.enabled


def _picture(asset_id: str, emotion: str, diameter: int = 76) -> MascotPicture:
    cid = f'mascot-{asset_id.replace(".", "-")}-{diameter}@briefing'
    return MascotPicture(image=InlineImage(cid=cid, data=asset_id.encode()), width=diameter, height=diameter,
                         alt=f'Kit, {emotion}', asset_id=asset_id)


def test_the_persona_opens_with_a_byline_and_signs_the_outro_in_both_renderings(tmp_path):
    """The byline as a newspaper prints its author's (operator, 2026-12-19): name, role, and the round portrait
    centred on a hairline, the intro below it at full width; the signature closes the outro."""
    config = _persona_config(tmp_path)
    selection = _selection()
    text = complete_text(selection, PersonaBriefingAnswer(**_persona_answer()), config)[0]
    assert (text.mood, text.outro.split('\n')[0]) == ('calm', 'And finally: the horse won.')
    coffee, wink = _picture('emotes.coffee', 'calm'), _picture('emotes.wink', 'playful', 40)
    shown = MascotShown(intro=coffee, outro=wink, name='Kit', role='Market robot')
    issue = render_issue(selection, text, config, _NOW, mascot=shown)
    html = issue.html
    intro_img = '<img src="cid:mascot-emotes-coffee-76@briefing" width="76" height="76" alt="Kit, calm"'
    byline = html.index('>Kit</p>')
    assert html.index('Test Briefing') < byline < html.index('>Market robot</p>') < html.index(intro_img)
    # The portrait sits between two hairlines; the intro follows the byline's table, in no cell of its own.
    row = html[html.index('<tr>', byline):html.index('</tr>', byline)]
    assert row.count('class="fx-hairline"') == 2 and row.index(intro_img) > row.index('fx-hairline')
    assert html.index('</table></div>', byline) < html.index('A calm day.') < html.index('Rates held')
    assert '<td valign="top">' not in html                                   # the old picture-beside-text cell
    # The outro closes the stories — after the feeds, before the legend — and its signature follows it.
    signature = html.index('cid:mascot-emotes-wink-40@briefing')
    assert html.index('Coin slides') < html.index('And finally: the horse won.') < signature
    assert signature < html.rindex('>Kit</p>') < html.rindex('>Market robot</p>')
    assert html.rindex('>Market robot</p>') < html.index('Engine: flagged = cited inside an engine alarm')
    plain = issue.text.split('\n')
    assert plain[:3] == ['Test Briefing · Tuesday, 1 December', '', 'Kit, Market robot']
    assert 'The robot asked for a rematch.' in issue.text and plain.count('— Kit, Market robot') == 1
    assert [image.cid for image in issue.images] == ['mascot-emotes-coffee-76@briefing',
                                                     'mascot-emotes-wink-40@briefing']
    # The outro is prose: it counts toward the limit.
    assert issue.words == prose_words(text) and prose_words(text) - prose_words(
        text.model_copy(update={'outro': ''})) == 11
    # The same picture twice travels once.
    once = render_issue(selection, text, config, _NOW, mascot=MascotShown(intro=coffee, outro=coffee, name='Kit'))
    assert [image.cid for image in once.images] == ['mascot-emotes-coffee-76@briefing']
    # No role: the name alone, in the byline and the signature. No outro: the byline, but no signature.
    quiet = render_issue(selection, text.model_copy(update={'outro': ''}), config, _NOW,
                         mascot=MascotShown(intro=coffee, outro=wink, name='Kit'))
    assert quiet.html.count('>Kit</p>') == 1 and 'cid:mascot-emotes-wink' not in quiet.html
    assert quiet.text.split('\n')[2] == 'Kit' and '— Kit' not in quiet.text
    # Without the mascot the outro still closes the issue, unsigned, and no byline opens it.
    bare = render_issue(selection, text, config, _NOW)
    assert 'And finally: the horse won.' in bare.html and 'cid:' not in bare.html and '>Kit</p>' not in bare.html
    assert 'class="fx-hairline"' not in bare.html and bare.text.split('\n')[2] == 'A calm day.'


def test_a_list_in_the_intro_is_a_list_and_the_models_markdown_never_shows_as_asterisks(tmp_path):
    """19 December, the first issue written as a persona: the top three came back as '- **Washington:** …' lines,
    printed with their asterisks and dashes. A run of '- ' lines is a list like the issue's others, a list line's
    leading label stays bold, and any other Markdown emphasis is dropped, in both renderings."""
    config = _persona_config(tmp_path)
    selection = _selection()
    answer = _persona_answer()
    answer['intro'] = ('Good morning, a **curious** contrast.\n\n- **Washington:** a hearing.\n- **Chips:** shares '
                       'fell.\n\nMore on Monday.')
    answer['top'][0]['title'] = '**Rates** held'
    text = complete_text(selection, PersonaBriefingAnswer(**answer), config)[0]
    issue = render_issue(selection, text, config, _NOW)
    assert '**' not in issue.html and '**' not in issue.text
    assert '<ul class="fx-intro" style="margin:0 0 10px;padding-left:18px;color:#444444">' in issue.html  # recoloured
    assert ('<li style="margin:0 0 4px"><strong style="font-weight:700">Washington:</strong> a hearing.</li>'
            '<li style="margin:0 0 4px"><strong style="font-weight:700">Chips:</strong> shares fell.</li></ul>'
            in issue.html)
    assert 'a curious contrast.</p>' in issue.html and '>Rates held</p>' in issue.html
    assert issue.html.index('</ul>') < issue.html.index('More on Monday.')
    assert '- Washington: a hearing.' in issue.text and '- Rates held' in issue.text


def test_the_intro_and_her_report_keep_one_marked_phrase_each_in_bold_with_markup_on(tmp_path):
    """30 December: the stories carried a bold key phrase and the intro and her report none. With markup on, each
    paragraph and list line of the intro and of her report keeps its first marked phrase of 2 to 8 words in bold;
    a second mark, a mark too short or too long and every mark with markup off are dropped, never shown."""
    config = _co_config(tmp_path, markup=True)
    strong = '<strong style="font-weight:700">'
    intro = ('Good morning, **a quiet** start and **another mark**.\n\n- SpaceX wants **Starlink on the Moon** '
             'soon.\n- Bets came **early**.\n- **Washington:** a hearing.')
    report = 'My view: the bank wants **time to watch wages**, not **a pause**.'
    text = _co_text(config, intro=intro, field_report=_co_text(config).field_report.model_copy(update={'text': report}))
    html = render_issue(_selection(), text, config, _NOW, mascot=_co_shown()).html
    assert f'Good morning, {strong}a quiet</strong> start and another mark.</p>' in html
    assert f'<li style="margin:0 0 4px">SpaceX wants {strong}Starlink on the Moon</strong> soon.</li>' in html
    assert '<li style="margin:0 0 4px">Bets came early.</li>' in html                         # one word: no bold
    assert f'<li style="margin:0 0 4px">{strong}Washington:</strong> a hearing.</li>' in html  # the label, as before
    assert f'My view: the bank wants {strong}time to watch wages</strong>, not a pause.</p>' in html
    assert '**' not in html
    plain = render_issue(_selection(), text, config, _NOW, mascot=_co_shown()).text
    assert '**' not in plain and '- SpaceX wants Starlink on the Moon soon.' in plain
    off = render_issue(_selection(), text, config.model_copy(update={'markup': False}), _NOW, mascot=_co_shown()).html
    assert 'wants Starlink on the Moon soon.' in off and 'wants time to watch wages, not a pause.' in off


def test_a_text_is_cut_at_a_sentence_end_never_mid_word():
    """The model copies what it is given: an outcome line once ended in '… Senator John Kenn'."""
    text = 'Senators rebuked the chief. Both parties joined in. Republican Senator John Kennedy said more.'
    assert clip_sentences(text, 200) == text                                         # short enough: untouched
    assert clip_sentences(text, 60) == 'Senators rebuked the chief. Both parties joined in.'
    assert clip_sentences('One very long first sentence without any end in sight here', 30) == 'One very long first sentence …'
    assert clip_sentences('  spaced\n out  ', 50) == 'spaced out' and clip_sentences('', 10) == ''



# ── the second correspondent ─────────────────────────────────────────────────

def _co_config(tmp_path: Path, **overrides: object) -> BriefingConfig:
    card, co_card = tmp_path / 'CARD.md', tmp_path / 'CO.md'
    card.write_text('# Kit — character card\n\nA dry, exact machine that likes people.', encoding='utf-8')
    co_card.write_text('# Ana — character card\n\nShe patches in to where a story happens.', encoding='utf-8')
    persona = BriefingPersonaConfig(enabled=True, name='Kit', role='Market robot', card=str(card),
                                    co={'enabled': True, 'character': 'ana', 'name': 'Ana', 'role': 'Field robot',
                                        'card': str(co_card)})
    values = dict(briefing_id='test', title='Test Briefing', timezone='Europe/Berlin', prompt_version=11,
                  persona=persona)
    values.update(overrides)
    return BriefingConfig(**values)


def _co_answer() -> dict:
    answer = _answer()
    for section, marks in (('top', ['co', 'lead']), ('tech', ['lead']), ('feeds', ['lead'])):
        answer[section] = [{**entry, 'by': by} for entry, by in zip(answer[section], marks)]
    return {**answer, 'mood': 'calm',
            'field_report': {'section': 'top', 'index': 0, 'place': 'Capital City', 'mood': 'pensive',
                             'text': 'My view: the bank wants time.'},
            'editorial': [{'speaker': 'lead', 'text': 'Rates held, again.'},
                          {'speaker': 'co', 'text': 'Patience is a policy too.'}],
            'scene': ''}


def test_a_second_correspondent_needs_a_persona_a_character_an_instruction_and_plain_templates(tmp_path):
    co = {'enabled': True, 'character': 'ana'}
    with pytest.raises(ValueError, match='persona.co needs persona'):
        BriefingConfig(briefing_id='x', prompt_version=11, persona=BriefingPersonaConfig(co=co))
    with pytest.raises(ValueError, match='persona.co needs briefing v11'):
        BriefingConfig(briefing_id='x', prompt_version=10, persona=BriefingPersonaConfig(enabled=True, co=co))
    with pytest.raises(ValueError, match='needs a character'):
        BriefingPersonaConfig(enabled=True, co={'enabled': True})
    with pytest.raises(ValueError, match=r'may name only \{name\} and \{place\}'):
        BriefingPersonaConfig(co={'handover': 'over to {name} in {city}'})
    assert BriefingConfig(briefing_id='x', prompt_name='own_family', prompt_version=3,
                          persona=BriefingPersonaConfig(enabled=True, co=co)).persona.co.enabled
    # Off by default, as in the public example configuration.
    assert not BriefingConfig(briefing_id='x').persona.co.enabled


def test_with_a_second_correspondent_the_instruction_carries_both_cards_and_the_window(tmp_path):
    config = _co_config(tmp_path, markup=True)
    assert answer_shape(config) is CoMarkedBriefingAnswer
    assert answer_shape(config.model_copy(update={'markup': False})) is CoBriefingAnswer
    marked = _co_answer()
    for section in ('top', 'tech', 'feeds'):
        marked[section] = [{**entry, 'bold': '', 'images': []} for entry in marked[section]]
    provider = _Provider(marked)
    writer = BriefingWriter(provider, PromptBuilder(_PROMPTS), config, None, co_card=tmp_path / 'CO.md', co_name='Ana')
    written = writer.write(_selection(), 'd', CoWindow(report=True, scenes={'scene-a': 'a story about racks'}))
    prompt, schema = provider.prompts[0], json.dumps(provider.schemas[0])
    assert 'A dry, exact machine' in prompt and 'She patches in to where a story happens.' in prompt
    assert 'a second correspondent, Ana (Field robot)' in prompt and '"field_report_open": true' in prompt
    assert '"scenes": [{"scene": "scene-a", "when": "a story about racks"}]' in prompt
    assert 'never write a handover' in prompt and 'outro' not in prompt
    for field in ('"field_report"', '"editorial"', '"scene"', '"by"'):
        assert field in schema, field
    assert '"outro"' not in schema
    assert isinstance(written.answer, CoMarkedBriefingAnswer) and written.answer.field_report.place == 'Capital City'
    # No window named: nothing opens.
    writer.write(_selection(), 'd')
    assert '"field_report_open": false' in provider.prompts[1] and '"scenes": []' in provider.prompts[1]
    # The lines both wrote lately travel with the window — and only when there are some.
    assert '"recent_lines"' not in provider.prompts[0] + provider.prompts[1]
    writer.write(_selection(), 'd', CoWindow(report=False, scenes={}, recent=[
        {'kind': 'editorial', 'speaker': 'co', 'text': 'Patience is policy.'}]))
    assert '"recent_lines": [{"kind": "editorial", "speaker": "co", "text": "Patience is policy."}]' in provider.prompts[2]
    # v11 without a second correspondent reads exactly as v10.
    v10, v11 = _Provider(_persona_answer()), _Provider(_persona_answer())
    BriefingWriter(v10, PromptBuilder(_PROMPTS), _persona_config(tmp_path), None).write(_selection(), 'd')
    BriefingWriter(v11, PromptBuilder(_PROMPTS), _persona_config(tmp_path, prompt_version=11), None).write(
        _selection(), 'd')
    assert v10.prompts == v11.prompts




def test_v13_reads_the_recent_lines_keeps_the_report_off_its_label_and_saves_serious_for_bad_news(tmp_path):
    provider = _Provider(_co_answer())
    config = _co_config(tmp_path, prompt_version=13)
    BriefingWriter(provider, PromptBuilder(_PROMPTS), config, None, co_card=tmp_path / 'CO.md', co_name='Ana').write(
        _selection(), 'd', CoWindow(report=True, scenes={}, recent=[
            {'kind': 'editorial', 'speaker': 'co', 'text': 'Patience is policy.'}]))
    prompt = provider.prompts[0]
    assert '"recent_lines" in the data, when present, are what you both wrote in the last issues' in prompt
    assert '"Ana · patched in from" and the place right above it' in prompt
    assert '"serious" only when the day\'s leading story is bad news for people' in prompt
    assert 'Never write about the sources or about what the data does not say' in prompt
    # Without a second correspondent nothing of hers is read.
    plain = _Provider(_persona_answer())
    BriefingWriter(plain, PromptBuilder(_PROMPTS), _persona_config(tmp_path, prompt_version=13), None).write(
        _selection(), 'd')
    assert 'recent_lines' not in plain.prompts[0] and 'patched in' not in plain.prompts[0]

def test_a_credit_names_a_file_titled_in_another_script_by_the_subject_it_shows():
    image = StoryImage(kind='company', subject='Example Bank', item='Q1', commons='例銀行ロゴ.svg',
                       licence='Public domain', artist='', tile=Path('tile.png'), raw=Path('raw.png'))
    assert credit_name(image) == 'Example Bank'
    # A title in Latin script stays as filed, accents, digits and punctuation included.
    for title in ('Example logo 2024.svg', 'Société Exemple – logo (2025).png'):
        assert credit_name(StoryImage(**{**image.__dict__, 'commons': title})) == title.rsplit('.', 1)[0]
    # Without a subject to fall back on, the title stands.
    assert credit_name(StoryImage(**{**image.__dict__, 'subject': ''})) == '例銀行ロゴ'

def _co_shown(report: bool = True) -> MascotShown:
    return MascotShown(intro=_picture('emotes.coffee', 'calm'), outro=_picture('emotes.wink', 'playful', 40),
                       name='Kit', role='Market robot', co_name='Ana', co_role='Field robot',
                       co_report=_picture('emotes.ana.city', 'pensive') if report else None,
                       co_outro=_picture('emotes.ana.wink', 'playful', 40), co_colour='#ff00aa')


def _co_text(config: BriefingConfig, **update: object) -> BriefingText:
    text = complete_text(_selection(), CoBriefingAnswer(**_co_answer()), config)[0]
    return text.model_copy(update={'handover': '… and now over to Ana, who has just patched in from Capital City.',
                                   'report_label': 'Ana · patched in from Capital City', **update})


def test_a_field_report_day_shows_two_heads_the_handover_the_report_the_marks_and_the_editorial(tmp_path):
    config = _co_config(tmp_path)
    selection = _selection()
    text = _co_text(config)
    assert [w.by for w in text.top] == ['co', 'lead'] and text.editorial[1].speaker == 'co'
    issue = render_issue(selection, text, config, _NOW, mascot=_co_shown())
    html = issue.html
    # Both heads in one row between two hairlines, the persona first, each its name and role above its portrait.
    row = html[html.index('<tr>', html.index('fx-rule')):html.index('</tr>', html.index('fx-rule'))]
    assert row.count('class="fx-hairline"') == 2
    assert (row.index('>Kit</p>') < row.index('>Market robot</p>') < row.index('cid:mascot-emotes-coffee-76')
            < row.index('>Ana</p>') < row.index('>Field robot</p>') < row.index('cid:mascot-emotes-ana-city-76'))
    # The intro, then the handover, then the report with her bar and its label, then the stories.
    handover = html.index('… and now over to Ana, who has just patched in from Capital City.')
    assert html.index('A calm day.') < handover < html.index('background:#ff00aa') < html.index(
        'Ana · patched in from Capital City') < html.index('My view: the bank wants time.') < html.index('Rates held')
    # Every written story's source line starts with its correspondent's name; a one-line item carries none.
    assert '<span style="font-weight:600">Ana</span> · Paper' in html
    assert '<span style="font-weight:600">Kit</span> · Wire' in html
    assert '<span style="font-weight:600">Kit</span> · AI Letter' in html
    assert '<span style="font-weight:600">Kit</span> · Engine: flagged' in html
    assert html.count('<span style="font-weight:600">') == 4
    # The editorial after the feeds, each line led by its speaker; both signatures under it, the persona first.
    editorial = html.index('Rates held, again.')
    assert html.index('Coin slides') < editorial < html.index('Patience is a policy too.')
    assert html.index('>Kit:</strong>') < editorial and html.index('>Ana:</strong>') > editorial
    assert editorial < html.index('cid:mascot-emotes-wink-40') < html.index('cid:mascot-emotes-ana-wink-40')
    assert html.index('cid:mascot-emotes-ana-wink-40') < html.index('Engine: flagged = cited inside')
    # The plain-text twin carries the same, line for line.
    plain = issue.text.split('\n')
    assert plain[2] == 'Kit, Market robot · Ana, Field robot'
    assert '… and now over to Ana, who has just patched in from Capital City.' in plain
    assert '— Ana · patched in from Capital City: My view: the bank wants time.' in plain
    assert '  Ana · Paper · ' in issue.text and 'Kit: Rates held, again.' in plain and 'Ana: Patience is a policy too.' in plain
    assert plain.count('— Kit, Market robot · Ana, Field robot') == 1
    assert [image.cid for image in issue.images] == ['mascot-emotes-coffee-76@briefing', 'mascot-emotes-wink-40@briefing',
                                                     'mascot-emotes-ana-city-76@briefing',
                                                     'mascot-emotes-ana-wink-40@briefing']
    # The report and the editorial are prose; the handover is the code's and is not.
    bare = text.model_copy(update={'field_report': None, 'editorial': []})
    assert prose_words(text) - prose_words(bare) == 6 + 3 + 5


def test_a_day_without_a_report_keeps_one_head_the_marks_and_the_editorial_and_marks_can_be_off(tmp_path):
    config = _co_config(tmp_path)
    text = _co_text(config, field_report=None, handover='', report_label='')
    html = render_issue(_selection(), text, config, _NOW, mascot=_co_shown(report=False)).html
    assert html.count('>Ana</p>') == 1 and 'patched in' not in html and 'background:#ff00aa' not in html
    row = html[html.index('<tr>', html.index('fx-rule')):html.index('</tr>', html.index('fx-rule'))]
    assert 'Ana' not in row and row.count('cid:') == 1
    assert '<span style="font-weight:600">Ana</span> · Paper' in html and 'Patience is a policy too.' in html
    assert 'cid:mascot-emotes-ana-wink-40' in html                     # the editorial is signed by both, every day
    unmarked_text = text.model_copy(update={section: [w.model_copy(update={'by': ''}) for w in getattr(text, section)]
                                            for section in ('top', 'tech', 'feeds')})
    quiet = render_issue(_selection(), unmarked_text, config, _NOW, mascot=_co_shown(report=False))
    assert '<span style="font-weight:600">' not in quiet.html and '  Ana · Paper' not in quiet.text
