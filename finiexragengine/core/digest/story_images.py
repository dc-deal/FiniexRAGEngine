"""Rule-bound images for the briefing's stories — who or what a story is about, as a free file from Wikidata and
Wikimedia Commons, or nothing.

The writing call names the subjects of each story (`ImageSubject`): the person the story is about, a product, the
company, a symbol (a coin, or the country of a currency). This unit ranks them in exactly that order — whatever order
the answer gave — and decides whether a free file exists: the first two subjects with one are shown (two as a split
tile, the higher rank top left), one alone as its own tile, and none at all is the last answer. It never chooses a
picture of its own and never shows a news photo: an image says who or what the story is about, or the story has
none.

- **Name → Wikidata item.** First by the English Wikipedia title (it follows redirects and understands a
  disambiguated title such as "Ripple (company)"). **The title wins:** when its item is of the right kind, its file or
  nothing — never a namesake's (the US agency has no logo; a Czech agency of the same English name has one). Only
  when the title gives no item of the right kind (a disambiguation page, a place, a person) is Wikidata's search
  asked for an exact label or alias.
- **A category per kind**, checked on the item's classes (P31) and, where they are not listed, one level above
  them (P279): a company must be an organization (a business, a bank, a central bank, an agency …); a symbol a
  cryptocurrency, a blockchain, a currency or a country. A disambiguation page is never anything. So "Solana" finds
  the blockchain, not the town in the Philippines whose flag once stood there, and "Maple" finds no company in the
  computer-algebra software of that name.
- **Item → Commons file, by kind.** A person must be an instance of human (Q5) and gives its image (P18) — and is
  asked for only when the story's headline names them (`person_in_headline`), so a spokesperson merely quoted never
  is. A product, a company or a symbol must not be human: a product or a company gives its logo (P154) — never a
  product photo —, a symbol its logo, else its flag (P41). A product must also have a maker in Wikidata (developer,
  manufacturer or owner): a title can name something else entirely — "Gemini 4" is a 1965 spaceflight, and its
  mission patch once stood beside a story on a language model. A claim marked deprecated or ended (P582) is skipped;
  a preferred one comes first.
- **File → thumbnail** at one of Commons' standard widths (other widths are throttled), with its licence and author.

On the network it is polite and bounded: one request at a time with a pause between them, a 429 or 503 waited out
by its `Retry-After`, and a deadline for the whole stage — past it the rest of the issue goes without images. A
lookup never blocks an issue: a failure is a note in the census and the story has no image.
"""
import logging
import re
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

import httpx

from finiexragengine.core.digest.image_cache import ImageCache
from finiexragengine.types.digest_types import CommonsFile, ImageCensus, ImageSubject, StoryImage, StoryTile

logger = logging.getLogger(__name__)

_WIKIPEDIA = 'https://en.wikipedia.org/w/api.php'
_WIKIDATA = 'https://www.wikidata.org/w/api.php'
_COMMONS = 'https://commons.wikimedia.org/w/api.php'
_THUMB_WIDTH = 250            # a Commons standard thumbnail width, more than twice the tile's image box
_TRIES = 3
_MAX_WAIT_SECONDS = 60.0
_HUMAN = 'Q5'
# The rule's order, enforced here whatever order the answer gave.
KIND_RANK: Dict[str, int] = {'person': 0, 'product': 1, 'company': 2, 'symbol': 3}
_SHOWN = 2                    # a story shows at most two subjects: a split tile
_MAKERS = ('P178', 'P176', 'P127')          # developer, manufacturer, owned by — what makes an item a product
_DISAMBIGUATION = 'Q4167410'
# The classes each kind must belong to — directly, or through one parent class (P279). Checked against the
# entities' labels on 2026-12-12.
_CATEGORIES: Dict[str, frozenset] = {
    'company': frozenset({
        'Q43229',      # organization
        'Q4830453',    # business
        'Q783794',     # company
        'Q6881511',    # enterprise
        'Q891723',     # public company
        'Q167037',     # corporation
        'Q778575',     # conglomerate
        'Q658255',     # subsidiary company
        'Q1589009',    # privately held company
        'Q18388277',   # technology company
        'Q22687',      # bank
        'Q66344',      # central bank
        'Q327333',     # government agency
        'Q47913',      # intelligence agency
        'Q163740',     # nonprofit organization
        'Q157031',     # foundation
        'Q11691',      # stock exchange
        'Q484652',     # international organization
    }),
    'symbol': frozenset({
        'Q13479982',   # cryptocurrency
        'Q20514253',   # blockchain
        'Q8142',       # currency
        'Q10836209',   # digital currency
        'Q6256',       # country
        'Q3624078',    # sovereign state
    }),
}
_PARTICLES = {'de', 'da', 'di', 'du', 'la', 'le', 'van', 'von', 'der', 'den', 'al', 'el', 'bin', 'jr', 'sr'}


def person_in_headline(headline: str, name: str) -> bool:
    """Whether a story is about a person, as far as a rule can tell: its headline names them — any part of the name
    of two letters or more, as a whole word ("Huang" in "Nvidia CEO Jensen Huang testifies"). A spokesperson quoted
    in the text, and not in the headline, is not what the story is about."""
    words = {word.casefold() for word in re.findall(r"[\w'’-]+", headline)}
    parts = [part.casefold() for part in re.findall(r"[\w'’-]+", name)]
    return any(len(part) >= 2 and part not in _PARTICLES and part in words for part in parts)


class _OutOfTime(Exception):
    """The stage's deadline passed — the remaining stories go without images."""


class StoryImages:
    """Resolves each story's subjects to an image, through the cache."""

    def __init__(self, cache: ImageCache, *, contact: str = '', deadline_seconds: float = 120.0,
                 pause_seconds: float = 0.5, client: Optional[httpx.Client] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._cache = cache
        self._deadline_seconds = deadline_seconds
        self._pause = pause_seconds
        self._sleep = sleep
        self._clock = clock
        # Wikimedia asks automated clients to name themselves and a contact; the contact is the machine's to give.
        agent = 'briefing-images/1.0' + (f' ({contact})' if contact else '')
        self._client = client or httpx.Client(timeout=20.0, follow_redirects=True)
        self._client.headers['User-Agent'] = agent
        self._ends_at = 0.0
        self._out_of_time = False
        self._census = ImageCensus()
        self._parent_classes: Dict[str, frozenset] = {}

    def resolve(self, stories: Sequence[Sequence[ImageSubject]]) -> List[Optional[StoryTile]]:
        """One tile or None per story, in the stories' order: the first two subjects with a free file, in the rule's
        order and two different items, as a split tile — or the one found, as its own. The census of this call is
        `census`."""
        self._census = ImageCensus()
        self._ends_at = self._clock() + self._deadline_seconds
        self._out_of_time = False
        found: List[Optional[StoryTile]] = []
        for subjects in stories:
            images: List[StoryImage] = []
            for subject in sorted(subjects, key=lambda chosen: KIND_RANK.get(chosen.kind, len(KIND_RANK))):
                if len(images) == _SHOWN:
                    break
                image = self._image_for(subject)
                if image is not None and all(image.item != kept.item for kept in images):
                    images.append(image)
            found.append(self._tile(images))
        self._cache.save()
        return found

    def _image_for(self, subject: ImageSubject) -> Optional[StoryImage]:
        """One subject's image: from the cache when it is fresh there, else looked up — never past the deadline."""
        self._census.lookups += 1
        fresh, cached = self._cache.get(subject.kind, subject.name)
        if fresh:
            self._census.cache_hits += 1
            return cached
        if self._out_of_time:
            return None
        try:
            image = self._cache.put(subject.kind, subject.name, self._find(subject))
        except _OutOfTime:
            self._out_of_time = True
            self._census.notes.append(f'image deadline {self._deadline_seconds:.0f}s reached')
            return None
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            # A failed lookup is not "no free image": nothing is cached, the next issue asks again.
            self._census.notes.append(f'image lookup failed: {type(exc).__name__}')
            logger.warning('[BRIEFING] image lookup for %s %r failed: %s', subject.kind, subject.name,
                           type(exc).__name__)
            return None
        if image is not None:
            self._census.fetched += 1
        return image

    def _tile(self, images: List[StoryImage]) -> Optional[StoryTile]:
        if not images:
            return None
        try:
            tile = self._cache.tile_for(images)
        except (OSError, ValueError) as exc:
            self._census.notes.append(f'image tile failed: {type(exc).__name__}')
            return None
        if len(tile.images) > 1:
            self._census.splits += 1
        return tile

    @property
    def census(self) -> ImageCensus:
        return self._census

    # ── the rule ─────────────────────────────────────────────────────────────

    def _find(self, subject: ImageSubject) -> Optional[CommonsFile]:
        """The free file of the item the name means, or None. The Wikipedia title wins: an item of the right kind
        there gives its file or nothing. Wikidata's search is asked only when the title gave no such item, and its
        first exact match of the right kind with a file is taken."""
        titles = self._title_items(subject.name)
        for item in titles:
            if self._fits(subject.kind, item):
                commons = self._file_of(subject.kind, item)
                return self._thumbnail(item, commons) if commons else None
        for item in self._label_items(subject.name):
            if item in titles or not self._fits(subject.kind, item):
                continue
            commons = self._file_of(subject.kind, item)
            if commons:
                return self._thumbnail(item, commons)
        return None

    def _title_items(self, name: str) -> List[str]:
        """The item of the English Wikipedia article of that title, following redirects."""
        pages = self._get(_WIKIPEDIA, {'action': 'query', 'format': 'json', 'titles': name, 'redirects': 1,
                                       'prop': 'pageprops', 'ppprop': 'wikibase_item'}).get('query', {}).get('pages', {})
        return [page['pageprops']['wikibase_item'] for page in pages.values()
                if page.get('pageprops', {}).get('wikibase_item')]

    def _label_items(self, name: str) -> List[str]:
        """Items whose English label or alias is exactly the name, in Wikidata's ranking."""
        wanted = ' '.join(name.split()).casefold()
        hits = self._get(_WIKIDATA, {'action': 'wbsearchentities', 'format': 'json', 'search': name,
                                     'language': 'en', 'uselang': 'en', 'type': 'item', 'limit': 10}).get('search', [])
        return [hit['id'] for hit in hits if hit.get('id')
                and (hit.get('label', '').casefold() == wanted
                     or hit.get('match', {}).get('text', '').casefold() == wanted)]

    def _fits(self, kind: str, item: str) -> bool:
        """Whether the item is of the kind: a person human; a product, a company or a symbol not human and never a
        disambiguation page; a product with a maker; a company or a symbol in its category, directly or through one
        parent class."""
        classes = {value.get('id') for value in self._values(item, 'P31') if isinstance(value, dict)}
        if _DISAMBIGUATION in classes:
            return False
        if kind == 'person':
            return _HUMAN in classes
        if _HUMAN in classes:
            return False
        if kind == 'product':
            return any(self._values(item, prop) for prop in _MAKERS)
        category = _CATEGORIES.get(kind, frozenset())
        if classes & category:
            return True
        return any(self._parents(cls) & category for cls in classes)

    def _parents(self, cls: str) -> frozenset:
        """A class's direct parent classes (P279), asked once a process: the same few classes recur every day."""
        if cls not in self._parent_classes:
            self._parent_classes[cls] = frozenset(value.get('id') for value in self._values(cls, 'P279')
                                                  if isinstance(value, dict))
        return self._parent_classes[cls]

    def _file_of(self, kind: str, item: str) -> Optional[str]:
        """A person's image; a product's or a company's logo only — never a product photo; a symbol's logo, else
        its flag."""
        if kind == 'person':
            return next(iter(self._values(item, 'P18')), None)
        for prop in ('P154', 'P41') if kind == 'symbol' else ('P154',):
            files = self._values(item, prop)
            if files:
                return files[0]
        return None

    def _values(self, item: str, prop: str) -> List[Any]:
        """A property's current values: preferred rank first; deprecated, ended (P582) and value-less claims out."""
        claims = self._get(_WIKIDATA, {'action': 'wbgetclaims', 'format': 'json', 'entity': item,
                                       'property': prop}).get('claims', {}).get(prop, [])
        usable = [claim for claim in claims
                  if claim.get('rank') != 'deprecated' and 'P582' not in claim.get('qualifiers', {})
                  and claim.get('mainsnak', {}).get('snaktype') == 'value']
        usable.sort(key=lambda claim: claim.get('rank') != 'preferred')
        return [claim['mainsnak']['datavalue']['value'] for claim in usable]

    def _thumbnail(self, item: str, commons: str) -> Optional[CommonsFile]:
        pages = self._get(_COMMONS, {'action': 'query', 'format': 'json', 'titles': f'File:{commons}',
                                     'prop': 'imageinfo', 'iiprop': 'url|extmetadata', 'iiurlwidth': _THUMB_WIDTH,
                                     'iiextmetadatafilter': 'LicenseShortName|Artist'}).get('query', {}).get('pages', {})
        info = next((page.get('imageinfo', [None])[0] for page in pages.values() if page.get('imageinfo')), None)
        if not info or not info.get('thumburl'):
            return None
        meta = info.get('extmetadata', {})
        artist = ' '.join(re.sub(r'<[^>]+>', '', meta.get('Artist', {}).get('value', '')).split())
        return CommonsFile(item=item, commons=commons, licence=meta.get('LicenseShortName', {}).get('value', ''),
                           artist=artist[:80], data=self._fetch(info['thumburl']).content)

    # ── the network ──────────────────────────────────────────────────────────

    def _get(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        return self._fetch(url, params).json()

    def _fetch(self, url: str, params: Optional[Dict[str, Any]] = None) -> httpx.Response:
        """One polite request: a pause first, a 429 or 503 waited out by its Retry-After (three tries), never past
        the stage's deadline."""
        for attempt in range(_TRIES):
            self._wait(self._pause)
            self._census.requests += 1
            response = self._client.get(url, params=params)
            if response.status_code not in (429, 503) or attempt == _TRIES - 1:
                response.raise_for_status()
                return response
            retry_after = response.headers.get('Retry-After', '')
            wait = min(float(retry_after) if retry_after.isdigit() else 10.0 * (attempt + 1), _MAX_WAIT_SECONDS)
            # Named before the wait: past the deadline the wait never happens, and the note must not claim it.
            self._census.notes.append(f'{response.status_code} from {response.url.host} · Retry-After {wait:.0f}s')
            self._wait(wait)
        raise httpx.HTTPError('unreachable')

    def _wait(self, seconds: float) -> None:
        if self._clock() + seconds > self._ends_at:
            raise _OutOfTime()
        if seconds > 0:
            self._sleep(seconds)
