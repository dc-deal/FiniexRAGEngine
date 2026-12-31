"""Rule-bound images for the briefing's stories — Wikidata and Commons through a fake transport, no network.

The rule: the subjects are ranked person, product, company, symbol — by the code, whatever order the answer gave —
and the first two with a free file are shown (two as a split tile, the higher rank top left); none at all is the
last answer. A person must be human, a product, a company or a symbol must not be, and a product shows only its logo.
A lookup never blocks an issue: a throttle is waited out, a deadline cuts the rest, and a failure is a note, not a
cache entry.
"""
import io
from typing import Any, Dict, List

import httpx
from PIL import Image

from finiexragengine.core.digest.image_cache import ImageCache
from finiexragengine.core.digest.story_images import StoryImages, person_in_headline
from finiexragengine.types.digest_types import ImageSubject


def _png() -> bytes:
    out = io.BytesIO()
    Image.new('RGBA', (120, 40), (200, 30, 30, 255)).save(out, format='PNG')
    return out.getvalue()


def _claim(value: Any, rank: str = 'normal', ended: bool = False) -> Dict[str, Any]:
    return {'rank': rank, 'qualifiers': {'P582': [{}]} if ended else {},
            'mainsnak': {'snaktype': 'value', 'datavalue': {'value': value}}}


BUSINESS, HUMAN, SOFTWARE = {'id': 'Q4830453'}, {'id': 'Q5'}, {'id': 'Q7397'}


class _Wiki:
    """A small Wikipedia, Wikidata and Commons: titles to items, search hits, claims, files."""

    def __init__(self) -> None:
        self.titles: Dict[str, str] = {'Example Corp': 'Q1', 'Ripple (company)': 'Q2', 'Jane Doe': 'Q3',
                                       'Canada': 'Q16', 'Bitcoin': 'Q8', 'Nofile Corp': 'Q7', 'Exa Model': 'Q20',
                                       'Exa Device': 'Q21', 'Exa 4': 'Q30', 'Solana': 'Q40', 'Maple': 'Q60',
                                       'Watch Agency': 'Q50', 'Exa Exchange': 'Q70'}
        self.search: Dict[str, List[Dict[str, Any]]] = {
            'Hyperthing': [{'id': 'Q10', 'label': 'Hyperthing Labs'}, {'id': 'Q9', 'label': 'Hyperthing'}],
            'Solana': [{'id': 'Q41', 'label': 'Solana'}, {'id': 'Q42', 'label': 'Solana'}],
            'Maple': [{'id': 'Q61', 'label': 'Maple'}],
            'Watch Agency': [{'id': 'Q51', 'label': 'Watch Agency'}]}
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
            'Q20': {'P31': [_claim(SOFTWARE)], 'P178': [_claim({'id': 'Q1'})], 'P154': [_claim('Exa Model logo.svg')]},
            # A title that names something else entirely: a spaceflight with a mission patch, no maker.
            'Q30': {'P31': [_claim({'id': 'Q752783'})], 'P154': [_claim('Exa Four patch.png')]},
            # The week of 2026-12-07: a title that is a disambiguation page, a town with a flag, the coin itself.
            'Q40': {'P31': [_claim({'id': 'Q4167410'})]},
            'Q41': {'P31': [_claim({'id': 'Q24764'})], 'P41': [_claim('Flag of Solana, Cagayan.svg')]},
            'Q42': {'P31': [_claim({'id': 'Q13479982'})], 'P154': [_claim('Solana logo.svg')]},
            # A software of the company's name, with a logo; the title itself is a plant genus.
            'Q60': {'P31': [_claim({'id': 'Q16521'})]},
            'Q61': {'P31': [_claim({'id': 'Q830340'})], 'P154': [_claim('Maple software logo.svg')]},
            # The title's agency has no logo; a namesake abroad has one.
            'Q50': {'P31': [_claim({'id': 'Q47913'})], 'P41': [_claim('Agency seal.svg')]},
            'Q51': {'P31': [_claim({'id': 'Q327333'})], 'P154': [_claim('Other agency logo.svg')]},
            # A class known only through its parent: a kind of exchange that is a business.
            'Q70': {'P31': [_claim({'id': 'Q999'})], 'P154': [_claim('Exa Exchange logo.svg')]},
            'Q999': {'P279': [_claim({'id': 'Q4830453'})]},
            'Q21': {'P31': [_claim({'id': 'Q1183543'})], 'P18': [_claim('Exa Device photo.jpg')]},   # a photo only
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
    (tile,) = resolver.resolve([[_s('company', 'Example Corp')]])
    (image,) = tile.images
    assert (image.kind, image.item, image.commons, image.licence) == ('company', 'Q1', 'Example logo.svg', 'Public domain')
    assert (tile.width, tile.height, tile.alt) == (96, 52, 'Example Corp') and tile.path == image.tile
    assert image.raw.exists() and resolver.census.fetched == 1 and resolver.census.cache_hits == 0
    # A disambiguated title reaches its item too — the case an exact-label search missed.
    assert resolver.resolve([[_s('company', 'Ripple (company)')]])[0].images[0].commons == 'Ripple logo.svg'

    calls = len(wiki.calls)
    again = _resolver(tmp_path, wiki).resolve([[_s('company', 'Example Corp')]])
    assert again[0].images[0].commons == 'Example logo.svg' and len(wiki.calls) == calls     # no request at all


def test_the_code_ranks_person_product_company_symbol_and_shows_the_first_two_as_a_split_tile(tmp_path):
    """The answer's order is only a hint: here it named the symbol first, and the code still puts the person top left."""
    resolver = _resolver(tmp_path, _Wiki())
    split, product_over_company, stand_in, nothing = resolver.resolve([
        [_s('symbol', 'Bitcoin'), _s('company', 'Example Corp'), _s('person', 'Jane Doe')],
        [_s('company', 'Example Corp'), _s('product', 'Exa Model')],
        [_s('company', 'Nofile Corp'), _s('symbol', 'Bitcoin')],             # no logo → the coin stands in
        [_s('company', 'Nobody Anywhere')]])                                  # no item at all
    assert [image.kind for image in split.images] == ['person', 'company']   # the symbol, third, is not shown
    assert (split.width, split.height, split.alt) == (120, 64, 'Jane Doe / Example Corp')
    assert split.path.name.startswith('split_') and split.path.exists()
    assert [image.kind for image in product_over_company.images] == ['product', 'company']
    assert [image.commons for image in stand_in.images] == ['Bitcoin.svg'] and nothing is None
    assert resolver.census.splits == 2
    # The same pair again: the split tile is baked once.
    again = _resolver(tmp_path, _Wiki()).resolve([[_s('person', 'Jane Doe'), _s('company', 'Example Corp')]])
    assert again[0].path == split.path
    # "No free image" is remembered: the next issue asks nothing for it.
    assert resolver.resolve([[_s('company', 'Nobody Anywhere')]]) == [None] and resolver.census.cache_hits == 1


def test_a_person_must_be_human_a_product_shows_only_its_logo_and_one_item_is_shown_once(tmp_path):
    resolver = _resolver(tmp_path, _Wiki())
    person, company_named_like_a_person, person_named_like_a_company, device, twice = resolver.resolve(
        [[_s('person', 'Jane Doe')], [_s('company', 'Jane Doe')], [_s('person', 'Example Corp')],
         [_s('product', 'Exa Device')],                                       # only a photo: never shown
         [_s('product', 'Example Corp'), _s('company', 'Example Corp')]])     # one item under two kinds
    assert person.images[0].commons == 'Jane Doe 2024.jpg' and person.images[0].artist == 'A. Photographer'
    assert person.path.name.endswith('_round.png')
    assert company_named_like_a_person is None and person_named_like_a_company is None and device is None
    assert len(twice.images) == 1 and twice.width == 96                       # not split with itself


def test_a_product_needs_a_maker_in_wikidata_so_a_namesake_never_lends_its_logo(tmp_path):
    """'Gemini 4' is a 1965 spaceflight: its mission patch once stood beside a story on a language model."""
    resolver = _resolver(tmp_path, _Wiki())
    namesake, product = resolver.resolve([[_s('product', 'Exa 4'), _s('company', 'Example Corp')],
                                          [_s('product', 'Exa Model')]])
    assert [image.commons for image in namesake.images] == ['Example logo.svg']        # the company alone
    assert product.images[0].commons == 'Exa Model logo.svg'                            # a developer: shown


def test_each_kind_has_its_category_and_the_title_wins_over_a_namesake(tmp_path):
    """The images of the week of 2026-12-07 that were wrong: a town's flag for a coin, a software's logo for a
    lending firm, a foreign agency's logo for a domestic one."""
    coin, software, agency, exchange = _resolver(tmp_path, _Wiki()).resolve([
        [_s('symbol', 'Solana')],               # title: a disambiguation page → search → the town fails, the coin fits
        [_s('company', 'Maple')],               # title: a plant genus → search → a software is no organization
        [_s('company', 'Watch Agency')],        # the title's agency fits but has no logo: no namesake's logo instead
        [_s('company', 'Exa Exchange')]])       # its class is a business one level up
    assert coin.images[0].commons == 'Solana logo.svg'
    assert software is None and agency is None
    assert exchange.images[0].commons == 'Exa Exchange logo.svg'


def test_a_person_counts_only_when_the_headline_names_them():
    assert person_in_headline('Nvidia CEO Jensen Huang testifies before senators', 'Jensen Huang')
    assert person_in_headline('Xi warns on tariffs', 'Xi Jinping')                         # any part of the name
    assert not person_in_headline('Ripple accelerates plans to make XRP quantum-safe', 'Brad Garlinghouse')
    assert not person_in_headline('Banks of the world gather', 'Ursula von der Leyen')     # particles never match
    assert not person_in_headline('Huangpu river floods', 'Jensen Huang')                  # whole words only


def test_a_symbol_falls_back_to_its_flag_preferred_first_deprecated_and_ended_claims_skipped(tmp_path):
    (flag,) = _resolver(tmp_path, _Wiki()).resolve([[_s('symbol', 'Canada')]])
    assert flag.images[0].commons == 'Flag of Canada.svg'


def test_an_exact_label_is_the_fallback_when_wikipedia_has_no_page_and_only_then_is_searched(tmp_path):
    wiki = _Wiki()
    (tile,) = _resolver(tmp_path, wiki).resolve([[_s('company', 'Hyperthing')]])
    assert tile.images[0].item == 'Q9'                       # 'Hyperthing Labs' ranked first, but not exact
    searched = len(wiki.calls)
    _resolver(tmp_path / 'b', wiki).resolve([[_s('company', 'Example Corp')]])       # a title hit: no search
    assert 'www.wikidata.org' in wiki.calls[searched:] and wiki.calls[searched:].count('en.wikipedia.org') == 1


def test_a_throttle_is_waited_out_by_its_retry_after(tmp_path):
    wiki = _Wiki()
    wiki.throttle = [429]
    resolver = _resolver(tmp_path, wiki)
    (tile,) = resolver.resolve([[_s('company', 'Example Corp')]])
    assert tile is not None and 3.0 in resolver.waits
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
