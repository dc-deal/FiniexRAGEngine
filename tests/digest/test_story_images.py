"""Rule-bound images for the briefing's stories — Wikidata and Commons through a fake transport, no network.

The rule: the first subject with a free file wins, in the order the writing call gave them (company, person,
symbol), and none at all is the fourth answer. A person must be human, a company or a symbol must not be. A lookup
never blocks an issue: a throttle is waited out, a deadline cuts the rest, and a failure is a note, not a cache entry.
"""
import io
from typing import Any, Dict, List, Optional

import httpx
from PIL import Image

from finiexragengine.core.digest.image_cache import ImageCache
from finiexragengine.core.digest.story_images import StoryImages
from finiexragengine.types.digest_types import ImageSubject


def _png() -> bytes:
    out = io.BytesIO()
    Image.new('RGBA', (120, 40), (200, 30, 30, 255)).save(out, format='PNG')
    return out.getvalue()


def _claim(value: Any, rank: str = 'normal', ended: bool = False) -> Dict[str, Any]:
    return {'rank': rank, 'qualifiers': {'P582': [{}]} if ended else {},
            'mainsnak': {'snaktype': 'value', 'datavalue': {'value': value}}}


BUSINESS, HUMAN = {'id': 'Q4830453'}, {'id': 'Q5'}


class _Wiki:
    """A small Wikipedia, Wikidata and Commons: titles to items, search hits, claims, files."""

    def __init__(self) -> None:
        self.titles: Dict[str, str] = {'Example Corp': 'Q1', 'Ripple (company)': 'Q2', 'Jane Doe': 'Q3',
                                       'Canada': 'Q16', 'Bitcoin': 'Q8', 'Nofile Corp': 'Q7'}
        self.search: Dict[str, List[Dict[str, Any]]] = {
            'Hyperthing': [{'id': 'Q10', 'label': 'Hyperthing Labs'}, {'id': 'Q9', 'label': 'Hyperthing'}]}
        self.claims: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
            'Q1': {'P31': [_claim(BUSINESS)], 'P154': [_claim('Example logo.svg')]},
            'Q2': {'P31': [_claim(BUSINESS)], 'P154': [_claim('Ripple logo.svg')]},
            'Q3': {'P31': [_claim(HUMAN)], 'P18': [_claim('Jane Doe 2024.jpg')]},
            'Q7': {'P31': [_claim(BUSINESS)]},
            'Q8': {'P31': [_claim({'id': 'Q13479982'})], 'P154': [_claim('Bitcoin.svg')]},
            'Q9': {'P31': [_claim(BUSINESS)], 'P154': [_claim('Hyperthing logo.png')]},
            'Q16': {'P31': [_claim({'id': 'Q6256'})],
                    'P41': [_claim('Old flag.svg', rank='deprecated'), _claim('Older flag.svg', ended=True),
                            _claim('Flag B.svg'), _claim('Flag of Canada.svg', rank='preferred')]},
        }
        self.throttle: List[int] = []           # status codes to answer before the next Commons answer
        self.calls: List[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        host = request.url.host
        self.calls.append(host)
        if host == 'upload.wikimedia.org':
            return httpx.Response(200, content=_png())
        if host == 'en.wikipedia.org':
            item = self.titles.get(params['titles'])
            page = {'pageprops': {'wikibase_item': item}} if item else {'missing': ''}
            return httpx.Response(200, json={'query': {'pages': {'1' if item else '-1': page}}})
        if host == 'www.wikidata.org' and params['action'] == 'wbsearchentities':
            return httpx.Response(200, json={'search': self.search.get(params['search'], [])})
        if host == 'www.wikidata.org':
            values = self.claims.get(params['entity'], {}).get(params['property'], [])
            return httpx.Response(200, json={'claims': {params['property']: values} if values else {}})
        if self.throttle:
            return httpx.Response(self.throttle.pop(0), headers={'Retry-After': '3'})
        name = params['titles'].removeprefix('File:')
        info = {'thumburl': f'https://upload.wikimedia.org/thumb/{name}.png',
                'extmetadata': {'LicenseShortName': {'value': 'CC BY-SA 4.0' if name.endswith('jpg') else 'Public domain'},
                                'Artist': {'value': '<a href="x">A. Photographer</a>'}}}
        return httpx.Response(200, json={'query': {'pages': {'5': {'imageinfo': [info]}}}})


def _resolver(tmp_path: Any, wiki: _Wiki, deadline: float = 60.0) -> StoryImages:
    waits: List[float] = []
    clock = [0.0]

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock[0] += seconds

    resolver = StoryImages(ImageCache(tmp_path), deadline_seconds=deadline, pause_seconds=0.1,
                           client=httpx.Client(transport=httpx.MockTransport(wiki.handler)),
                           sleep=sleep, clock=lambda: clock[0])
    resolver.waits = waits
    return resolver


def _s(kind: str, name: str) -> ImageSubject:
    return ImageSubject(kind=kind, name=name)


def test_a_company_gets_its_logo_by_its_wikipedia_title_and_the_cache_answers_the_next_issue(tmp_path):
    wiki = _Wiki()
    resolver = _resolver(tmp_path, wiki)
    (image,) = resolver.resolve([[_s('company', 'Example Corp')]])
    assert (image.kind, image.item, image.commons, image.licence) == ('company', 'Q1', 'Example logo.svg', 'Public domain')
    assert image.tile.exists() and resolver.census.fetched == 1 and resolver.census.cache_hits == 0
    # A disambiguated title reaches its item too — the case an exact-label search missed.
    assert resolver.resolve([[_s('company', 'Ripple (company)')]])[0].commons == 'Ripple logo.svg'

    calls = len(wiki.calls)
    again = _resolver(tmp_path, wiki).resolve([[_s('company', 'Example Corp')]])
    assert again[0].commons == 'Example logo.svg' and len(wiki.calls) == calls        # no request at all


def test_the_first_subject_with_a_free_file_wins_and_none_at_all_is_the_fourth_answer(tmp_path):
    resolver = _resolver(tmp_path, _Wiki())
    found = resolver.resolve([[_s('company', 'Nofile Corp'), _s('symbol', 'Bitcoin')],     # no logo → the coin
                              [_s('company', 'Nobody Anywhere')],                          # no item at all
                              []])                                                          # nothing named
    assert found[0].kind == 'symbol' and found[0].commons == 'Bitcoin.svg'
    assert found[1] is None and found[2] is None
    census = resolver.census
    assert (census.lookups, census.fetched, census.cache_hits) == (3, 1, 0)
    # "No free image" is remembered: the next issue asks nothing for it.
    assert resolver.resolve([[_s('company', 'Nobody Anywhere')]]) == [None] and resolver.census.cache_hits == 1


def test_a_person_must_be_human_and_a_company_or_a_symbol_must_not_be(tmp_path):
    resolver = _resolver(tmp_path, _Wiki())
    person, company_named_like_a_person, person_named_like_a_company = resolver.resolve(
        [[_s('person', 'Jane Doe')], [_s('company', 'Jane Doe')], [_s('person', 'Example Corp')]])
    assert person.commons == 'Jane Doe 2024.jpg' and person.artist == 'A. Photographer'
    assert company_named_like_a_person is None and person_named_like_a_company is None


def test_a_symbol_falls_back_to_its_flag_preferred_first_deprecated_and_ended_claims_skipped(tmp_path):
    (flag,) = _resolver(tmp_path, _Wiki()).resolve([[_s('symbol', 'Canada')]])
    assert flag.commons == 'Flag of Canada.svg'


def test_an_exact_label_is_the_fallback_when_wikipedia_has_no_page_and_only_then_is_searched(tmp_path):
    wiki = _Wiki()
    (image,) = _resolver(tmp_path, wiki).resolve([[_s('company', 'Hyperthing')]])
    assert image.item == 'Q9'                                   # 'Hyperthing Labs' ranked first, but not exact
    searched = len(wiki.calls)
    _resolver(tmp_path / 'b', wiki).resolve([[_s('company', 'Example Corp')]])       # a title hit: no search
    assert 'www.wikidata.org' in wiki.calls[searched:] and wiki.calls[searched:].count('en.wikipedia.org') == 1


def test_a_throttle_is_waited_out_by_its_retry_after(tmp_path):
    wiki = _Wiki()
    wiki.throttle = [429]
    resolver = _resolver(tmp_path, wiki)
    (image,) = resolver.resolve([[_s('company', 'Example Corp')]])
    assert image is not None and 3.0 in resolver.waits
    assert '429 from commons.wikimedia.org · Retry-After 3s' in resolver.census.notes


def test_the_deadline_cuts_the_rest_and_a_failure_is_a_note_never_a_cache_entry(tmp_path):
    resolver = _resolver(tmp_path, _Wiki(), deadline=0.05)       # shorter than one pause
    assert resolver.resolve([[_s('company', 'Example Corp')], [_s('symbol', 'Bitcoin')]]) == [None, None]
    assert resolver.census.notes == ['image deadline 0s reached'] and resolver.census.requests == 0
    assert ImageCache(tmp_path).get('company', 'Example Corp') == (False, None)

    wiki = _Wiki()
    wiki.throttle = [500]
    failing = _resolver(tmp_path, wiki)
    assert failing.resolve([[_s('company', 'Example Corp')]]) == [None]
    assert failing.census.notes == ['image lookup failed: HTTPStatusError']
    assert ImageCache(tmp_path).get('company', 'Example Corp') == (False, None)   # asked again next time
