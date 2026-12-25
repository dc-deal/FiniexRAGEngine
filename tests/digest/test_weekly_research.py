"""The weekly edition's web note: only what a citation carries — the provider's link marks taken out, each citation on
the sentence it stands in or follows, an uncited sentence dropped, tracking parameters removed — and one call per
topic in the second correspondent's voice, a failed call costing its topic the note and nothing else."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List

from finiexragengine.core.digest.weekly_research import WeeklyResearch, cited_note, clean_url
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.exceptions.ragengine_errors import LLMTimeoutError
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import BriefingItem, BriefingSelection, BriefingText, EditorialLine, WrittenTopic
from finiexragengine.types.llm_types import LlmUsage, ResearchAnswer, ResearchCitation

UTC = timezone.utc
_PROMPTS = Path(__file__).resolve().parents[2] / 'prompts'
_SATURDAY = datetime(2026, 12, 5, 7, 0, tzinfo=UTC)


def _answer(text: str, *spans: tuple, searches: int = 2) -> ResearchAnswer:
    """An answer whose citations cover `spans` — each (url, the exact text the span covers)."""
    citations = []
    for url, covered in spans:
        start = text.index(covered)
        citations.append(ResearchCitation(url=url, title=f'Title of {url}', start=start, end=start + len(covered)))
    return ResearchAnswer(text=text, citations=citations, searches=searches, usage=LlmUsage(1000, 100), usd=0.04)


def test_the_note_keeps_cited_sentences_without_their_marks_and_sources_without_tracking():
    mark_a = '([a.test](https://www.a.test/2026/story?utm_source=openai))'
    mark_b = '([b.test](https://b.test/x?id=7&utm_medium=x))'
    text = (f'On December 21, a magazine called it a turning point for U.S. schools. {mark_a} '
            f'Nobody else said much. A day later, a news site used the case in a wider debate. {mark_b}')
    note, dropped = cited_note(_answer(text, ('https://www.a.test/2026/story?utm_source=openai', mark_a),
                                       ('https://b.test/x?id=7&utm_medium=x', mark_b)), max_sentences=3)
    assert note is not None and dropped == 1                 # 'Nobody else said much.' carries no citation
    assert note.sentences == ['On December 21, a magazine called it a turning point for U.S. schools.',
                              'A day later, a news site used the case in a wider debate.']
    assert [(source.url, source.site) for source in note.sources] == [
        ('https://www.a.test/2026/story', 'a.test'), ('https://b.test/x?id=7', 'b.test')]
    assert note.sources[0].title == 'Title of https://www.a.test/2026/story?utm_source=openai'


def test_a_citation_over_words_keeps_them_and_the_cap_the_count_and_nothing_are_the_codes():
    text = 'The board met on Monday. The governor spoke on Tuesday. Traders shrugged on Wednesday.'
    answer = _answer(text, ('https://a.test/1', 'The board met'), ('https://b.test/2', 'governor spoke'),
                     ('https://a.test/1', 'Traders shrugged'))
    note, dropped = cited_note(answer, max_sentences=2)
    assert note.sentences == ['The board met on Monday.', 'The governor spoke on Tuesday.'] and dropped == 0
    assert [source.url for source in note.sources] == ['https://a.test/1', 'https://b.test/2']   # each once
    # Only https counts as a source; a sentence left without one goes.
    note, dropped = cited_note(_answer('It was said. ([x](http://plain.test/a))',
                                       ('http://plain.test/a', '([x](http://plain.test/a))')), 3)
    assert note is None and dropped == 1
    assert cited_note(_answer('NOTHING'), 3) == (None, 0) and cited_note(_answer('  '), 3) == (None, 0)
    # A bold byline in front goes, emphasis loses its marks, one link per site.
    text = '**Ana, field robot** On Monday the summit closed with a *short* declaration. Then it rained.'
    note, _dropped = cited_note(_answer(text, ('https://a.test/1', 'summit closed'), ('https://a.test/2', 'rained')), 3)
    assert note.sentences == ['On Monday the summit closed with a short declaration.', 'Then it rained.']
    assert [source.url for source in note.sources] == ['https://a.test/1']
    assert clean_url('https://a.test/p?utm_source=openai#page=1') == 'https://a.test/p#page=1'
    assert clean_url('ftp://a.test/p') == ''


class _Provider:
    def __init__(self, *answers: object) -> None:
        self.answers, self.prompts = list(answers), []

    def research(self, prompt: str) -> ResearchAnswer:
        self.prompts.append(prompt)
        answer = self.answers[len(self.prompts) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _config(tmp_path: Path) -> BriefingConfig:
    card, co_card = tmp_path / 'CARD.md', tmp_path / 'CO.md'
    card.write_text('# Kit', encoding='utf-8')
    co_card.write_text('# Ana — character card\n\nShe checks what people said.', encoding='utf-8')
    persona = {'enabled': True, 'name': 'Kit', 'card': str(card), 'assets': str(tmp_path / 'set'),
               'co': {'enabled': True, 'character': 'ana', 'name': 'Ana', 'card': str(co_card)}}
    return BriefingConfig(briefing_id='week', timezone='Europe/Berlin', weekdays=['sat'], format='weekly',
                          prompt_name='briefing_weekly', prompt_version=5, persona=persona,
                          weekly={'research': {'enabled': True, 'max_sentences': 2}})


def test_one_call_per_topic_in_her_voice_and_a_failed_call_costs_only_its_note(tmp_path):
    config = _config(tmp_path)
    story = BriefingItem(headline='Bank holds', facts='The bank held its rate.', source_name='Paper',
                         sent_at=_SATURDAY - timedelta(days=4))
    selection = BriefingSelection(since=_SATURDAY - timedelta(days=7), until=_SATURDAY, stories=1, top=[story])
    line = [EditorialLine(speaker='lead', text='It held.'), EditorialLine(speaker='co', text='And the yen barely moved.')]
    text = BriefingText(intro='Good morning.', top=[], more=[], tech=[], tech_more=[], week_ahead=[], today=[],
                        outcomes=[], topics=[WrittenTopic(title='The bank holds', stories=[0], lines=line,
                                                          summary='On Tuesday the bank held its rate.'),
                                             WrittenTopic(title='Second topic', stories=[0], lines=line)])
    cited = _answer('By Friday, one economist called the pause brave. ([e.test](https://e.test/a))',
                    ('https://e.test/a', '([e.test](https://e.test/a))'), searches=3)
    provider = _Provider(cited, LLMTimeoutError('slow'))
    research = WeeklyResearch(provider, PromptBuilder(_PROMPTS), config, tmp_path / 'CO.md', 'Ana', lead_name='Kit')
    written, run = research.run(text, selection, 'Saturday, 5 December 2026')
    prompt = provider.prompts[0]
    # v2 (the default) reads the topic's dialogue by name, so the note leaves out what the reader has just read.
    assert 'has just read this dialogue about it' in prompt
    assert 'Kit: It held.\nAna: And the yen barely moved.' in prompt
    assert 'Never name a private person' in prompt
    assert 'You are Ana' in prompt and 'She checks what people said.' in prompt
    assert 'Topic: The bank holds' in prompt and '(Tue 08:00): On Tuesday the bank held its rate.' in prompt
    assert 'Today is Saturday, 5 December 2026' in prompt and 'Write 1 to 2 short sentences' in prompt
    assert 'The bank held its rate.' in provider.prompts[1]        # no summary: the first story's facts
    assert written.topics[0].research.sentences == ['By Friday, one economist called the pause brave.']
    assert written.topics[1].research is None
    assert (run.topics, run.found, run.searches, run.failed, run.dropped) == (2, 1, 3, 1, 0)
    assert run.usd == 0.04 and run.notes == ['research failed for "Second topic": LLMTimeoutError: slow']


def test_the_first_version_still_renders_as_it_was_and_reads_no_dialogue(tmp_path):
    config = _config(tmp_path)
    config = config.model_copy(update={'weekly': config.weekly.model_copy(update={
        'research': config.weekly.research.model_copy(update={'prompt_version': 1})})})
    story = BriefingItem(headline='Bank holds', facts='The bank held its rate.', source_name='Paper',
                         sent_at=_SATURDAY - timedelta(days=4))
    selection = BriefingSelection(since=_SATURDAY - timedelta(days=7), until=_SATURDAY, stories=1, top=[story])
    topic = WrittenTopic(title='The bank holds', stories=[0], lines=[EditorialLine(speaker='lead', text='It held.')])
    prompt = WeeklyResearch(_Provider(), PromptBuilder(_PROMPTS), config, tmp_path / 'CO.md', 'Ana',
                            lead_name='Kit').prompt(topic, selection, 'Saturday')
    assert 'Topic: The bank holds' in prompt and 'It held.' not in prompt and 'private person' not in prompt
