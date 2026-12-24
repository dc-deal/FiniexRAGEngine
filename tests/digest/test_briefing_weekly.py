"""The weekly edition — the week's stories talked through by two correspondents, a topic at a time, and a closing
segment off the record: its configuration, the writer's data and answer, the code's settling, the topic rotation,
the census and both renderings."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Sequence

import pytest
from PIL import Image

from finiexragengine.core.digest.briefing_job import BriefingJob, format_census
from finiexragengine.core.digest.briefing_renderer import render_issue
from finiexragengine.core.digest.briefing_writer import BriefingWriter, complete_weekly, weekly_input, weekly_shape
from finiexragengine.core.digest.mascot import Mascot
from finiexragengine.core.digest.weekly_research import WeeklyResearch
from finiexragengine.core.digest.mail_sender import SendResult
from finiexragengine.core.llm.prompt_builder import PromptBuilder
from finiexragengine.core.observability.stage_timer import StageTimer
from finiexragengine.types.config_types.briefing_types import BriefingConfig
from finiexragengine.types.digest_types import (
    BriefingItem,
    BriefingSelection,
    EditorialLine,
    FollowedWeeklyAnswer,
    FollowedWeeklyTopic,
    ImageCensus,
    ImageSubject,
    InlineImage,
    LedWeeklyAnswer,
    LedWeeklyTopic,
    SinceThenCandidate,
    StoryImage,
    StoryTile,
    WeeklyAnswer,
    WeeklyTopic,
    WeeklyWindow,
    WrittenBriefing,
)
from finiexragengine.types.article_types import Article, ScoredArticle
from finiexragengine.exceptions.ragengine_errors import LLMTimeoutError
from finiexragengine.types.llm_types import LlmCompletion, LlmUsage, ResearchAnswer, ResearchCitation

UTC = timezone.utc
_PROMPTS = Path(__file__).resolve().parents[2] / 'prompts'
_SATURDAY = datetime(2026, 12, 5, 7, 0, 10, tzinfo=UTC)      # Sat 08:00:10 in Berlin
_FRIDAY_SLOT = datetime(2026, 12, 4, 5, 0, tzinfo=UTC)       # the daily's last issue, Fri 06:00 in Berlin


def _cards(tmp_path: Path) -> dict:
    card, co_card = tmp_path / 'CARD.md', tmp_path / 'CO.md'
    card.write_text('# Kit — character card\n\nA dry, exact machine.', encoding='utf-8')
    co_card.write_text('# Ana — character card\n\nShe patches in to where a story happens.', encoding='utf-8')
    return {'enabled': True, 'name': 'Kit', 'role': 'Market robot', 'card': str(card), 'assets': str(tmp_path / 'set'),
            'co': {'enabled': True, 'character': 'ana', 'name': 'Ana', 'role': 'Field robot', 'card': str(co_card)}}


def _config(tmp_path: Path, **overrides: object) -> BriefingConfig:
    values = dict(briefing_id='week', title='Test Weekly', timezone='Europe/Berlin', weekdays=['sat'], hour=8,
                  output_dir=str(tmp_path / 'out'), mail_source='inbox', max_words=400, refuse_over_words=500,
                  format='weekly', prompt_name='briefing_weekly', prompt_version=1, persona=_cards(tmp_path),
                  weekly={'topics': 2, 'daily_briefing': 'day',
                          'personal_topics': [{'topic': 'Sleep', 'hint': 'maintenance windows'},
                                              {'topic': 'Fitness'}, {'topic': 'Holidays'}]})
    values.update(overrides)
    return BriefingConfig(**values)


def _selection() -> BriefingSelection:
    """Three top stories (the last one after Friday's daily) and one tech story: the numbered list holds four."""
    def item(name: str, sent: datetime) -> BriefingItem:
        return BriefingItem(headline=f'{name} headline', facts=f'{name} facts.', source_name='Paper',
                            tag='Engine: cited', sent_at=sent, link=f'https://www.feed.test/{name}',
                            link_site='feed.test', context=[f'{name} context.'], article_id=name.lower())
    return BriefingSelection(since=_SATURDAY - timedelta(days=7), until=_SATURDAY, stories=40,
                             top=[item('Rates', _SATURDAY - timedelta(days=4)),
                                  item('Summit', _SATURDAY - timedelta(days=3)),
                                  item('Merger', _FRIDAY_SLOT + timedelta(hours=9))],
                             tech=[item('Chip', _SATURDAY - timedelta(days=2))])


def _line(speaker: str, text: str) -> EditorialLine:
    return EditorialLine(speaker=speaker, text=text)


def _answer(**overrides: object) -> WeeklyAnswer:
    values = dict(intro='Good morning, a week of patient banks.', mood='pensive',
                  topics=[WeeklyTopic(title='Banks wait, and a summit ends', stories=[0, 1],
                                      lines=[_line('lead', 'The bank held.'), _line('co', 'And the summit closed.')]),
                          WeeklyTopic(title='A merger late on Friday', stories=[2],
                                      lines=[_line('lead', 'Late on Friday, a merger.'), _line('co', 'Big one.')])],
                  off_record=[_line('lead', 'I slept in a maintenance window.'),
                              _line('co', 'I re-quantised instead.')])
    values.update(overrides)
    return WeeklyAnswer(**values)


# ── configuration ────────────────────────────────────────────────────────────

def test_the_weekly_edition_needs_both_correspondents_its_own_instruction_family_and_no_markup(tmp_path):
    assert _config(tmp_path).format == 'weekly'
    persona = _cards(tmp_path)
    with pytest.raises(ValueError, match='dialogue of two'):
        _config(tmp_path, persona={**persona, 'co': {'enabled': False}})
    with pytest.raises(ValueError, match='writes the daily format, not weekly'):
        _config(tmp_path, prompt_name='briefing', prompt_version=13)
    with pytest.raises(ValueError, match='markup must be off'):
        _config(tmp_path, markup=True)
    # The weekly family is refused for a daily issue, and a deployment's own family is its own to keep in step.
    with pytest.raises(ValueError, match='writes the weekly format, not daily'):
        BriefingConfig(briefing_id='x', prompt_name='briefing_weekly', prompt_version=1)
    assert _config(tmp_path, prompt_name='own_weekly').weekly.topics == 2
    assert BriefingConfig(briefing_id='x').format == 'daily'


# ── the writer ───────────────────────────────────────────────────────────────

def test_the_writer_reads_one_numbered_list_with_the_late_stories_marked_and_the_personal_topic(tmp_path):
    config = _config(tmp_path)
    week = WeeklyWindow(topics=2, late_since=_FRIDAY_SLOT, topic='Sleep', hint='maintenance windows')
    data = weekly_input(_selection(), week, config)
    assert [entry['index'] for entry in data['stories']] == [0, 1, 2, 3]
    assert [entry['headline'] for entry in data['stories']] == ['Rates headline', 'Summit headline',
                                                                'Merger headline', 'Chip headline']
    assert [entry['late'] for entry in data['stories']] == [False, False, True, False]
    assert data['stories'][2]['arrived'] == 'Fri 15:00' and data['stories'][0]['context'] == ['Rates context.']
    assert data['topics_max'] == 2 and data['personal_topic'] == {'topic': 'Sleep', 'hint': 'maintenance windows'}
    assert 'link' not in json.dumps(data) and 'Engine' not in json.dumps(data)
    # No daily named: nothing is late; no topic: no segment.
    bare = weekly_input(_selection(), WeeklyWindow(topics=2), config)
    assert not any(entry['late'] for entry in bare['stories']) and bare['personal_topic'] is None


class _Provider:
    def __init__(self, data: dict) -> None:
        self.data, self.prompts, self.schemas = data, [], []

    def complete_structured(self, prompt: str, json_schema: dict) -> LlmCompletion:
        self.prompts.append(prompt)
        self.schemas.append(json_schema)
        return LlmCompletion(data=self.data, usage=LlmUsage(prompt_tokens=8000, completion_tokens=1500), model='m')


def test_the_weekly_instruction_carries_both_cards_the_stories_and_asks_for_topics_and_the_segment(tmp_path):
    config = _config(tmp_path)
    provider = _Provider(_answer().model_dump())
    writer = BriefingWriter(provider, PromptBuilder(_PROMPTS), config, None, co_card=tmp_path / 'CO.md',
                            co_name='Ana')
    written = writer.write_weekly(_selection(), 'Saturday, 5 December 2026',
                                  WeeklyWindow(topics=2, late_since=_FRIDAY_SLOT, topic='Sleep'))
    prompt, schema = provider.prompts[0], json.dumps(provider.schemas[0])
    assert 'You write "Test Weekly", the weekly edition' in prompt and 'It is dated Saturday, 5 December 2026' in prompt
    assert 'A dry, exact machine.' in prompt and 'She patches in to where a story happens.' in prompt
    assert 'The first, Kit ("lead")' in prompt and 'Ana (Field robot) ("co")' in prompt
    assert 'at most 2 topics' in prompt and '"Merger headline"' in prompt and '"late": true' in prompt
    assert 'never a human biography' in prompt
    for field in ('"topics"', '"off_record"', '"mood"', '"stories"', '"lines"'):
        assert field in schema, field
    assert isinstance(written.answer, WeeklyAnswer) and written.answer.topics[1].stories == [2]



def _led_answer() -> LedWeeklyAnswer:
    """`_answer` as v3 writes it: the first topic with a summary too long by a sentence and two subjects, the second
    with no summary and no subject."""
    base = _answer()
    summaries = ['The bank held its rate. ' + ' '.join(['word'] * 80) + '.', '']
    subjects = [[ImageSubject(kind='company', name='Example Bank'), ImageSubject(kind='symbol', name='Canada')], []]
    topics = [LedWeeklyTopic(**topic.model_dump(), summary=summary, images=images)
              for topic, summary, images in zip(base.topics, summaries, subjects)]
    return LedWeeklyAnswer(**{**base.model_dump(), 'topics': [topic.model_dump() for topic in topics]})


def test_v3_asks_each_topic_for_a_summary_and_its_subjects_and_a_picture_per_topic_needs_it(tmp_path):
    """From `briefing_weekly` v3 (2026-12-24) a topic opens with what the report was, and names who or what it is
    about; an earlier version keeps the shape it was written for, and pictures per topic are the weekly's alone."""
    with pytest.raises(ValueError, match='a picture per topic needs briefing_weekly v3'):
        _config(tmp_path, image_sections=['topics'])
    with pytest.raises(ValueError, match='image_sections "topics" is the weekly edition'):
        BriefingConfig(briefing_id='day', image_sections=['topics'])
    led = _config(tmp_path, prompt_version=3, image_sections=['topics'])
    assert led.shows_images and not _config(tmp_path).shows_images
    assert weekly_shape(_config(tmp_path)) is WeeklyAnswer and weekly_shape(led) is LedWeeklyAnswer
    provider = _Provider(_led_answer().model_dump())
    writer = BriefingWriter(provider, PromptBuilder(_PROMPTS), led, None, co_card=tmp_path / 'CO.md', co_name='Ana')
    written = writer.write_weekly(_selection(), 'Saturday, 5 December 2026',
                                  WeeklyWindow(topics=2, late_since=_FRIDAY_SLOT, topic='Sleep'))
    prompt, schema = provider.prompts[0], json.dumps(provider.schemas[0])
    assert 'summary: what the report was' in prompt and 'the lines never repeat its facts' in prompt
    assert '"summary"' in schema and '"images"' in schema
    assert isinstance(written.answer, LedWeeklyAnswer) and written.answer.topics[0].images[1].name == 'Canada'
    provider = _Provider(_answer().model_dump())
    BriefingWriter(provider, PromptBuilder(_PROMPTS), _config(tmp_path), None, co_card=tmp_path / 'CO.md',
                   co_name='Ana').write_weekly(_selection(), 'Saturday', WeeklyWindow(topics=2))
    assert '"summary"' not in json.dumps(provider.schemas[0])

# ── the code decides ─────────────────────────────────────────────────────────

def test_the_code_keeps_each_story_in_one_topic_drops_empty_topics_and_cuts_past_the_most(tmp_path):
    config = _config(tmp_path)
    answer = _answer(topics=[
        WeeklyTopic(title='First', stories=[0, 9, 0, 1], lines=[_line('lead', 'One.'), _line('co', ' ')]),
        WeeklyTopic(title='Taken', stories=[1], lines=[_line('lead', 'Again.')]),          # its story is taken
        WeeklyTopic(title='Mute', stories=[2], lines=[_line('lead', '  ')]),               # no dialogue
        WeeklyTopic(title='', stories=[3], lines=[_line('co', 'Chips.')]),                  # no title
        WeeklyTopic(title='Third', stories=[2], lines=[_line('lead', 'Over.')])])            # past the most (2)
    text, dropped = complete_weekly(_selection(), answer, config)
    assert [(topic.title, topic.stories) for topic in text.topics] == [('First', [0, 1]), ('Chip headline', [3])]
    assert [line.text for line in text.topics[0].lines] == ['One.']
    assert dropped == ['topic "Taken" (no story)', 'topic "Mute" (no dialogue)', 'topic "Third" (over 2)']
    assert text.mood == 'pensive' and len(text.off_record) == 2 and text.top == []
    assert text.also == [2]                     # the story no kept topic took is listed under them
    # Nothing left: the week's stories with their own headlines — an edition always goes out.
    fallback, dropped = complete_weekly(_selection(), _answer(topics=[]), config)
    assert fallback.topics == [] and [item.title for item in fallback.top][0] == 'Rates headline'
    assert fallback.also == []                  # the daily layout shows every story already
    assert dropped == ['every topic']


# ── the run ──────────────────────────────────────────────────────────────────

def _cast(directory: Path) -> None:
    """Kit with a desk picture and a sign-off; Ana with a picture of one place, a plain one and her sign-off."""
    (directory / 'emotes').mkdir(parents=True)
    pictures = [('kit', 'desk', 'pensive', 'morning', {}), ('kit', 'wink', 'playful', 'sign-off', {}),
                ('ana', 'city', 'pensive', 'on-location', {'place': 'Capital City'}),
                ('ana', 'notes', 'pensive', 'on-location', {}), ('ana', 'wink', 'playful', 'sign-off', {})]
    assets = []
    for who, name, emotion, moment, extra in pictures:
        Image.new('RGBA', (60, 50), (0, 0, 255, 255)).save(directory / 'emotes' / f'{who}-{name}.png')
        assets.append({'id': f'emotes.{who}.{name}', 'file': f'emotes/{who}-{name}.png', 'category': 'emote',
                       'character': who, 'emotion': emotion, 'moment': moment, **extra})
    index = {'persona': {'id': 'kit', 'name': 'Kit'}, 'assets': assets,
             'characters': {'kit': {'name': 'Kit'}, 'ana': {'name': 'Ana', 'palette': ['#000000', '#ff00aa']}},
             'vocabulary': {'tone': {'positive': ['joy', 'playful', 'confident'], 'neutral': ['calm', 'pensive'],
                                     'concerned': ['serious']}}}
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')


class _Writer:
    def __init__(self, *answers: object) -> None:
        self.answers, self.weeks = list(answers), []
        self.calls = 0

    def write_weekly(self, selection: BriefingSelection, issue_date: str, week: WeeklyWindow) -> WrittenBriefing:
        answer = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        self.weeks.append(week)
        if isinstance(answer, Exception):
            raise answer
        return WrittenBriefing(answer=answer, prompt_tokens=1, completion_tokens=1, usd=0.05)


class _Sender:
    def __init__(self) -> None:
        self.related: List[InlineImage] = []

    def send(self, recipients: Sequence[str], subject: str, text: str, html: Optional[str] = None,
             related: Sequence[InlineImage] = ()) -> SendResult:
        self.related = list(related)
        return SendResult(accepted=len(recipients))


class _WeeklyJob(BriefingJob):
    def __init__(self, config: BriefingConfig, writer: _Writer, daily: Optional[BriefingConfig] = None,
                 sender: Optional[_Sender] = None, images: Optional[object] = None,
                 store: Optional[object] = None, research: Optional[WeeklyResearch] = None) -> None:
        directory = Path(config.persona.assets)
        super().__init__(config, database_url='unused', store=store, mail_store=None, feed_source_ids=['wire'],
                         writer=writer, sender=sender, mascot=Mascot(directory), co_mascot=Mascot(directory, 'ana'),
                         daily=daily, images=images, research=research)

    def select(self, now: datetime, timer: Optional[StageTimer] = None) -> BriefingSelection:
        return _selection()


def _daily(tmp_path: Path) -> BriefingConfig:
    return BriefingConfig(briefing_id='day', timezone='Europe/Berlin', weekdays=['mon', 'tue', 'wed', 'thu', 'fri'],
                          hour=6, output_dir=str(tmp_path / 'out'))


def test_an_edition_marks_the_late_stories_rotates_its_topic_and_keeps_both_for_the_next(tmp_path):
    config = _config(tmp_path)
    _cast(tmp_path / 'set')
    writer, sender = _Writer(_answer()), _Sender()
    result = _WeeklyJob(config, writer, _daily(tmp_path), sender).run(_SATURDAY, send=True,
                                                                      recipients=['reader@example.test'])
    week = writer.weeks[-1]
    assert week.late_since == _FRIDAY_SLOT and (week.topic, week.hint) == ('Sleep', 'maintenance windows')
    line = format_census(result)
    assert 'weekly: 2 topics (3 stories, 1 late) · also 1 (0 late) · dialogue 4 lines, 14 words' in line
    assert 'off the record: Sleep, 2 lines' in line and 'mood pensive (emotes.kit.desk)' in line
    assert 'outro' not in line and 'co:' not in line
    record = json.loads(Path(result.preview).with_suffix('.json').read_text(encoding='utf-8'))
    assert record['weekly']['personal_topic'] == 'Sleep'
    assert record['weekly']['topics'] == [{'title': 'Banks wait, and a summit ends', 'stories': [0, 1]},
                                          {'title': 'A merger late on Friday', 'stories': [2]}]
    assert record['weekly']['also'] == [3]
    # Both heads every week — hers among the pictures that name no place — and both signatures.
    assert [image.cid for image in sender.related] == [
        'mascot-emotes-kit-desk-76@briefing', 'mascot-emotes-kit-wink-40@briefing',
        'mascot-emotes-ana-notes-76@briefing', 'mascot-emotes-ana-wink-40@briefing']
    # The next Saturday takes the next topic; a test send at another hour is no edition and moves nothing.
    (Path(result.preview).parent / 'issue_2026-12-09_1530.json').write_text(
        json.dumps({'weekly': {'personal_topic': 'Holidays'}}), encoding='utf-8')
    _WeeklyJob(config, writer).run(_SATURDAY + timedelta(days=7), send=False)
    assert writer.weeks[-1].topic == 'Fitness' and writer.weeks[-1].late_since is None
    _WeeklyJob(config, writer).run(_SATURDAY + timedelta(days=14), send=False)
    _WeeklyJob(config, writer).run(_SATURDAY + timedelta(days=21), send=False)
    assert [week.topic for week in writer.weeks[-2:]] == ['Holidays', 'Sleep']          # through the list, and round



def _saturday(directory: Path) -> None:
    """The cast plus both in a Saturday picture, and two pictures of the two: one for a topic, one general."""
    index = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
    (directory / 'pairs').mkdir()
    for who in ('kit', 'ana'):
        Image.new('RGBA', (60, 50), (0, 255, 0, 255)).save(directory / 'emotes' / f'{who}-sat.png')
        index['assets'].append({'id': f'emotes.{who}.sat', 'file': f'emotes/{who}-sat.png', 'category': 'emote',
                                'character': who, 'emotion': 'calm', 'moment': 'weekend'})
    for name, extra in (('sleep', {'topic': 'Sleep'}), ('whisper', {'moment': 'off-the-record'})):
        Image.new('RGBA', (300, 200), (255, 0, 0, 255)).save(directory / 'pairs' / f'{name}.png')
        index['assets'].append({'id': f'pair.{name}', 'file': f'pairs/{name}.png', 'category': 'pair',
                                'characters': ['kit', 'ana'], 'emotion': 'joy', **extra})
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')


def test_both_heads_wear_saturday_and_the_two_stand_above_the_segment_its_topic_names_else_the_general_one(tmp_path):
    """The weekly edition's pictures (2026-12-22): the heads in their weekend pictures by the edition's tone (a pensive
    edition takes the calm one), and above the closing segment the picture its topic names — or, for a topic without
    one, the set's general picture of the two."""
    _cast(tmp_path / 'set')
    _saturday(tmp_path / 'set')
    config = _config(tmp_path, weekly={'topics': 2, 'personal_topics': [{'topic': 'Sleep', 'picture': 'pair.sleep'}]})
    sender = _Sender()
    result = _WeeklyJob(config, _Writer(_answer()), sender=sender).run(_SATURDAY, send=True,
                                                                     recipients=['reader@example.test'])
    assert [image.cid for image in sender.related] == [
        'mascot-emotes-kit-sat-76@briefing', 'mascot-emotes-kit-wink-40@briefing',
        'mascot-emotes-ana-sat-76@briefing', 'mascot-emotes-ana-wink-40@briefing', 'mascot-pair-sleep-200@briefing']
    line = format_census(result)
    assert 'mood pensive (emotes.kit.sat)' in line and 'off the record: Sleep, 2 lines (pair.sleep)' in line
    page = Path(result.preview).read_text(encoding='utf-8')         # the kept page carries it as a data: URI
    assert (page.index('Off the record · Sleep</h2>') < page.index('width="200" height="133" alt="Kit and Ana"')
            < page.index('I slept in a maintenance window.'))
    plain = config.model_copy(update={'weekly': config.weekly.model_copy(
        update={'personal_topics': [config.weekly.personal_topics[0].model_copy(update={'picture': ''})]})})
    result = _WeeklyJob(plain, _Writer(_answer())).run(_SATURDAY, send=False)
    assert 'off the record: Sleep, 2 lines (pair.whisper)' in format_census(result)


class _Images:
    """A resolver that knows one subject."""

    def __init__(self, tile: Path) -> None:
        self.tile, self.asked = tile, []
        self.census = ImageCensus()

    def resolve(self, stories):
        self.asked = [list(subjects) for subjects in stories]
        self.census = ImageCensus(lookups=sum(len(s) for s in stories), cache_hits=1, fetched=0)
        image = StoryImage(kind='company', subject='Example Bank', item='Q1', commons='Example logo.svg',
                           licence='Public domain', artist='', tile=self.tile, raw=self.tile)
        return [StoryTile(path=self.tile, width=96, height=52, alt='Example Bank', images=(image,))
                if any(subject.name == 'Example Bank' for subject in subjects) else None for subjects in stories]


def test_a_led_topic_opens_with_its_summary_beside_its_picture_and_the_census_counts_both(tmp_path):
    """The summary within 80 words, whole sentences (else its first story's facts), the picture looked up per topic
    and shown beside its headline, nothing where none was found; both renderings, the prose count and the census."""
    _cast(tmp_path / 'set')
    tile = tmp_path / 'tile_Q1_abcd1234.png'
    tile.write_bytes(b'png-bytes')
    config = _config(tmp_path, prompt_version=3, image_sections=['topics'])
    text, _dropped = complete_weekly(_selection(), _led_answer(), config)
    assert [topic.summary for topic in text.topics] == ['The bank held its rate.', 'Merger facts.']
    assert text.topics[0].images[0] == ImageSubject(kind='company', name='Example Bank') and text.topics[1].images == []
    images, sender = _Images(tile), _Sender()
    result = _WeeklyJob(config, _Writer(_led_answer()), sender=sender, images=images).run(
        _SATURDAY, send=True, recipients=['reader@example.test'])
    assert images.asked == [[ImageSubject(kind='company', name='Example Bank'),
                             ImageSubject(kind='symbol', name='Canada')], []]
    line = format_census(result)
    assert 'weekly: 2 topics (3 stories, 0 late) · summaries 2, 7 words · also 1 (0 late)' in line
    assert 'images 1/2 (cache 1/2, fetched 0)' in line
    assert 'tile_Q1_abcd1234@briefing' in [image.cid for image in sender.related]
    page = Path(result.preview).read_text(encoding='utf-8')
    assert (page.index('alt="Example Bank"') < page.index('Banks wait, and a summit ends</p>')
            < page.index('The bank held its rate.') < page.index('The bank held.</p>'))
    assert page.count('alt="Example Bank"') == 1                        # the second topic shows none
    issue = render_issue(_selection(), text, config, _SATURDAY)
    assert '- Banks wait, and a summit ends\n  The bank held its rate.\n  lead: The bank held.' in issue.text  # no cast
    assert issue.words == render_issue(_selection(), text.model_copy(update={'topics': [
        topic.model_copy(update={'summary': ''}) for topic in text.topics]}), config, _SATURDAY).words + 7

# ── since then (v5) ──────────────────────────────────────────────────────────

def _later(n: int, story: int, name: str, hours: int) -> SinceThenCandidate:
    """A later feed article of story `story`, `hours` after Friday's daily."""
    return SinceThenCandidate(n=n, story=story, article_id=name, title=f'{name} headline', source_id='wire',
                              url=f'https://www.wire.test/{name}', published_at=_FRIDAY_SLOT - timedelta(hours=hours),
                              similarity=0.6, summary=f'{name} summary.')


_LATER = [_later(0, 0, 'decision', 20), _later(1, 0, 'retold', 18), _later(2, 2, 'reaction', -15)]


def _followed_answer(*told: List[int]) -> FollowedWeeklyAnswer:
    """`_led_answer` as v5 writes it: each topic naming the later articles its second correspondent told."""
    led = _led_answer()
    topics = [FollowedWeeklyTopic(**topic.model_dump(), since_then=list(names)) for topic, names in zip(led.topics, told)]
    return FollowedWeeklyAnswer(**{**led.model_dump(), 'topics': [topic.model_dump() for topic in topics]})


def _since(**values: object) -> dict:
    weekly = {'topics': 2, 'daily_briefing': 'day', 'personal_topics': [{'topic': 'Sleep'}],
              'since_then': {'enabled': True, **values}}
    return dict(prompt_version=5, weekly=weekly)


def test_v5_reads_the_later_articles_beside_each_story_and_since_then_needs_it(tmp_path):
    """From `briefing_weekly` v5 (2026-12-24) a story may carry the feed articles that came after it, numbered across
    the edition — never a link — and a topic names the ones it told; an earlier version keeps its shape."""
    with pytest.raises(ValueError, match='weekly.since_then needs briefing_weekly v5'):
        _config(tmp_path, **{**_since(), 'prompt_version': 4})
    config = _config(tmp_path, **_since())
    assert weekly_shape(config) is FollowedWeeklyAnswer
    assert weekly_shape(_config(tmp_path, prompt_version=4)) is LedWeeklyAnswer
    week = WeeklyWindow(topics=2, late_since=_FRIDAY_SLOT, since_then=_LATER)
    stories = weekly_input(_selection(), week, config)['stories']
    assert stories[0]['since_then'] == [
        {'n': 0, 'headline': 'decision headline', 'source': 'wire.test', 'arrived': 'Thu 10:00',
         'facts': 'decision summary.'},
        {'n': 1, 'headline': 'retold headline', 'source': 'wire.test', 'arrived': 'Thu 12:00',
         'facts': 'retold summary.'}]
    assert 'since_then' not in stories[1] and stories[2]['since_then'][0]['n'] == 2
    assert 'url' not in json.dumps(stories)
    provider = _Provider(_followed_answer([0], [2]).model_dump())
    writer = BriefingWriter(provider, PromptBuilder(_PROMPTS), config, None, co_card=tmp_path / 'CO.md',
                            co_name='Ana')
    written = writer.write_weekly(_selection(), 'Saturday', week)
    assert 'What became of it is the "co"\'s to tell' in provider.prompts[0]
    assert '"decision headline"' in provider.prompts[0] and '"since_then"' in json.dumps(provider.schemas[0])
    assert isinstance(written.answer, FollowedWeeklyAnswer) and written.answer.topics[1].since_then == [2]


def test_a_topic_keeps_the_later_articles_of_its_own_stories_once_shown_under_its_sources_not_as_prose(tmp_path):
    config = _config(tmp_path, **_since())
    text, dropped = complete_weekly(_selection(), _followed_answer([0, 7, 2, 0], [2, 1]), config, _LATER)
    assert [[later.title for later in topic.since_then] for topic in text.topics] == [
        ['decision headline'], ['reaction headline']]
    assert dropped == ['since then 7 (unknown)', 'since then 2 (not its stories\')', 'since then 0 (told twice)',
                       'since then 1 (not its stories\')']
    assert text.topics[0].since_then[0].site == 'wire.test'
    issue = render_issue(_selection(), text, config, _SATURDAY)
    assert ('Since then</span> · <span style="font-weight:600">decision headline</span> · '
            '<a href="https://www.wire.test/decision"') in issue.html
    assert issue.html.index('Summit headline</span>') < issue.html.index('decision headline')
    assert '  Since then · decision headline · wire.test · Thu 10:00 · https://www.wire.test/decision' in issue.text
    bare = text.model_copy(update={'topics': [topic.model_copy(update={'since_then': []}) for topic in text.topics]})
    assert issue.words == render_issue(_selection(), bare, config, _SATURDAY).words
    assert 'Since then' not in render_issue(_selection(), bare, config, _SATURDAY).html


class _Later:
    """A vector store that knows three of the four stories and returns later articles for two of them."""

    def __init__(self) -> None:
        self.windows: List[tuple] = []

    def embeddings_by_id(self, article_ids: Sequence[str]) -> dict:
        vectors = {'rates': [0.0], 'summit': [1.0], 'merger': [2.0]}
        return {article_id: vectors[article_id] for article_id in article_ids if article_id in vectors}

    def query(self, vector, top_k, since, min_importance=None, until=None, exclude_source_ids=None,
              only_source_ids=None):
        self.windows.append((since, until, only_source_ids))
        def hit(name: str, similarity: float) -> ScoredArticle:
            at = _FRIDAY_SLOT - timedelta(hours=20)
            article = Article(article_id=name, source_id='wire', source_weight=1.0, url=f'https://www.wire.test/{name}',
                              title=f'{name} headline', summary='', language='en', published_at=at, fetched_at=at)
            return ScoredArticle(article=article, distance=1.0 - similarity, embedding=[])
        return {0.0: [hit('decision', 0.7), hit('retold', 0.6)], 2.0: [hit('reaction', 0.65)]}.get(vector[0], [])


def test_an_edition_looks_up_what_came_after_its_stories_and_counts_what_it_told(tmp_path):
    _cast(tmp_path / 'set')
    store = _Later()
    result = _WeeklyJob(_config(tmp_path, **_since()), _Writer(_followed_answer([0], [2])), store=store).run(
        _SATURDAY, send=False)
    assert [window[2] for window in store.windows] == [['wire']] * 3
    assert all(window[1] == _SATURDAY for window in store.windows)
    line = format_census(result)
    assert 'since then: 3 found for 2 of 3 stories · 2 told in 2 topics' in line
    record = json.loads(Path(result.preview).with_suffix('.json').read_text(encoding='utf-8'))
    assert [topic.get('since_then', []) and topic['since_then'][0]['url'] for topic in record['weekly']['topics']] == [
        'https://www.wire.test/decision', 'https://www.wire.test/reaction']
    # Switched off, nothing is looked up and the census says nothing of it.
    quiet = _WeeklyJob(_config(tmp_path, prompt_version=5), _Writer(_followed_answer([], [])), store=_Later()).run(
        _SATURDAY + timedelta(days=7), send=False)
    assert 'since then' not in format_census(quiet)


# ── the web note ─────────────────────────────────────────────────────────────

class _Researcher:
    """A research provider: one cited answer with an uncited sentence, then a timeout."""

    def __init__(self) -> None:
        self.prompts: List[str] = []

    def research(self, prompt: str) -> ResearchAnswer:
        self.prompts.append(prompt)
        if len(self.prompts) > 1:
            raise LLMTimeoutError('slow')
        mark = '([e.test](https://e.test/a?utm_source=openai))'
        text = f'By Friday, an economist called the pause brave. {mark} I liked that.'
        start = text.index(mark)
        return ResearchAnswer(text=text, searches=3, usd=0.04, citations=[
            ResearchCitation(url='https://e.test/a?utm_source=openai', title='E', start=start, end=start + len(mark))])


def test_her_web_note_stands_between_the_dialogue_and_the_sources_and_the_census_counts_its_cost(tmp_path):
    _cast(tmp_path / 'set')
    config = _config(tmp_path, prompt_version=5, weekly={'topics': 2, 'daily_briefing': 'day',
                                                          'personal_topics': [{'topic': 'Sleep'}],
                                                          'research': {'enabled': True}})
    assert not _config(tmp_path).weekly.research.enabled                       # off until switched on
    researcher = _Researcher()
    research = WeeklyResearch(researcher, PromptBuilder(_PROMPTS), config, tmp_path / 'CO.md', 'Ana')
    result = _WeeklyJob(config, _Writer(_answer()), research=research).run(_SATURDAY, send=False)
    assert len(researcher.prompts) == 2 and 'Topic: Banks wait, and a summit ends' in researcher.prompts[0]
    line = format_census(result)
    assert ('web: 2 topics · 1 found · 3 searches · 1 sentences dropped (no citation) · 1 failed · $0.0400'
            in line)
    assert '$0.0900' in line                                                    # the writing call and the note
    assert 'research failed for "A merger late on Friday": LLMTimeoutError: slow' in line
    page = Path(result.preview).read_text(encoding='utf-8')
    assert (page.index('And the summit closed.</p>') < page.index('Ana checked the web')
            < page.index('By Friday, an economist called the pause brave.</p>') < page.index('Rates headline</span>'))
    assert '<a href="https://e.test/a"' in page and 'I liked that' not in page and 'utm_source' not in page
    assert page.count('checked the web') == 1
    text, _dropped = complete_weekly(_selection(), _answer(), config)
    noted, _run = WeeklyResearch(_Researcher(), PromptBuilder(_PROMPTS), config, tmp_path / 'CO.md', 'Ana').run(
        text, _selection(), 'Saturday')
    issue = render_issue(_selection(), noted, config, _SATURDAY)
    assert '  lead: The bank held.\n  co: And the summit closed.\n  checked the web: By Friday' in issue.text  # no cast
    assert '  https://e.test/a\n  Rates headline' in issue.text
    assert issue.words == render_issue(_selection(), text, config, _SATURDAY).words     # not counted as prose
    record = json.loads(Path(result.preview).with_suffix('.json').read_text(encoding='utf-8'))
    assert record['weekly']['topics'][0]['research']['sources'][0]['url'] == 'https://e.test/a'
    assert 'research' not in record['weekly']['topics'][1]


def test_a_topic_the_list_no_longer_holds_starts_it_again_and_an_empty_list_has_no_segment(tmp_path):
    _cast(tmp_path / 'set')
    out = tmp_path / 'out' / 'week'
    out.mkdir(parents=True)
    (out / 'issue_2026-11-28_0800.json').write_text(json.dumps({'weekly': {'personal_topic': 'Gone'}}),
                                                    encoding='utf-8')
    writer = _Writer(_answer())
    _WeeklyJob(_config(tmp_path), writer).run(_SATURDAY, send=False)
    assert writer.weeks[-1].topic == 'Sleep'
    bare = _config(tmp_path, weekly={'topics': 2})
    result = _WeeklyJob(bare, _Writer(_answer(off_record=[]))).run(_SATURDAY, send=False)
    assert 'off the record —' in format_census(result)


def test_a_failed_call_sends_the_weeks_stories_with_their_own_headlines(tmp_path):
    _cast(tmp_path / 'set')
    from finiexragengine.exceptions.ragengine_errors import LLMError
    result = _WeeklyJob(_config(tmp_path), _Writer(LLMError('down'))).run(_SATURDAY, send=False)
    page = Path(result.preview).read_text(encoding='utf-8')
    assert 'Rates headline' in page and 'Off the record' not in page and result.fallbacks == 4
    assert 'writing failed' in format_census(result)


# ── the renderer ─────────────────────────────────────────────────────────────

def test_the_edition_renders_its_topics_dialogue_source_lines_and_the_segment_in_both_renderings(tmp_path):
    config = _config(tmp_path)
    _cast(tmp_path / 'set')
    # The answer lists the first topic's stories latest first; the edition shows them in the order they arrived.
    answer = _answer()
    answer.topics[0].stories = [1, 0]
    text, _dropped = complete_weekly(_selection(), answer, config)
    text = text.model_copy(update={'off_record_topic': 'Sleep'})
    lead, co = Mascot(tmp_path / 'set'), Mascot(tmp_path / 'set', 'ana')
    from finiexragengine.types.digest_types import MascotShown
    shown = MascotShown(intro=lead.portrait(lead.choose('pensive'), 76), outro=lead.portrait(lead.sign_off(), 40),
                        name='Kit', role='Market robot', co_name='Ana', co_role='Field robot',
                        co_report=co.portrait(co.on_location('', 'pensive'), 76),
                        co_outro=co.portrait(co.sign_off(), 40), co_colour=co.colour)
    issue = render_issue(_selection(), text, config, _SATURDAY, mascot=shown)
    html = issue.html
    assert issue.subject == 'Test Weekly · Saturday, 5 December'
    assert '>The week</h2>' in html and 'Off the record · Sleep</h2>' in html and 'Top stories' not in html
    assert 'Banks wait, and a summit ends' in html and '<strong class="fx-text"' in html
    assert html.index('The bank held.') < html.index('Rates headline</span> · Paper') < html.index('Summit headline')
    assert html.index('Summit headline') < html.index('A merger late on Friday')
    assert 'href="https://www.feed.test/Merger"' in html
    # The story no topic took: under the topics, before the closing segment, as the daily lists its further ones.
    assert html.index('A merger late on Friday') < html.index('>Also worth a look</h2>') < html.index('Chip headline')
    assert html.index('Chip headline') < html.index('Off the record · Sleep')
    assert html.count('emotes-ana-wink') == 1 and html.count('emotes-kit-wink') == 1
    plain = issue.text
    assert 'Kit, Market robot · Ana, Field robot' in plain
    assert '- Chip headline\n  Paper · Thu 08:00 · Engine: cited · also at https://www.feed.test/Chip' in plain
    assert ('- Banks wait, and a summit ends\n  Kit: The bank held.\n  Ana: And the summit closed.\n'
            '  Rates headline · Paper · Tue 08:00 · Engine: cited · also at https://www.feed.test/Rates\n'
            '  Summit headline · Paper · Wed 08:00') in plain
    assert 'OFF THE RECORD · SLEEP\nKit: I slept in a maintenance window.\nAna: I re-quantised instead.' in plain
    assert issue.words == len('Banks wait and a summit ends The bank held And the summit closed A merger late on '
                              'Friday Late on Friday a merger Big one I slept in a maintenance window I re quantised '
                              'instead Good morning a week of patient banks'.split())


def test_the_stories_no_topic_took_are_listed_in_the_order_they_arrived_the_late_ones_marked_new(tmp_path):
    config = _config(tmp_path)
    _cast(tmp_path / 'set')
    # One topic on the summit: the rates story (Tue), the chip story (Thu) and the merger (Fri, after the daily's last
    # issue) are listed — by arrival, not by their place in the list.
    answer = _answer(topics=[WeeklyTopic(title='The summit', stories=[1],
                                         lines=[_line('lead', 'It ended.'), _line('co', 'Quietly.')])])
    text, _dropped = complete_weekly(_selection(), answer, config)
    assert text.also == [0, 3, 2]
    text = text.model_copy(update={'late_since': _FRIDAY_SLOT})
    issue = render_issue(_selection(), text, config, _SATURDAY)
    html, plain = issue.html, issue.text
    assert html.index('Rates headline') < html.index('Chip headline') < html.index('Merger headline')
    assert html.count('>new</span> · Paper') == 1
    assert html.index('>new</span> · Paper') > html.index('Merger headline')
    assert ('ALSO WORTH A LOOK\n- Rates headline\n  Paper · Tue 08:00 · Engine: cited · also at https://www.feed.test/Rates\n'
            '- Chip headline\n  Paper · Thu 08:00 · Engine: cited · also at https://www.feed.test/Chip\n'
            '- Merger headline\n  new · Paper · Fri 15:00 · Engine: cited · also at https://www.feed.test/Merger') in plain
    # The list is the code's, not the model's: it adds no words to the budget.
    assert issue.words == len('The summit It ended Quietly I slept in a maintenance window I re quantised instead '
                              'Good morning a week of patient banks'.split())
    # Every story in a topic: no list.
    full = complete_weekly(_selection(), _answer(topics=[
        WeeklyTopic(title='All', stories=[0, 1, 2, 3], lines=[_line('lead', 'All of it.')])]), config)[0]
    assert full.also == [] and 'Also worth a look' not in render_issue(_selection(), full, config, _SATURDAY).html
