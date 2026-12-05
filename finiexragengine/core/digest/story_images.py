"""Rule-bound images for the briefing's stories — who or what a story is about, as a free file from Wikidata and
Wikimedia Commons, or nothing.

The writing call names up to three subjects per story in a fixed order (`ImageSubject`): the company the story is
about, else the person, else a symbol (a coin, or the country of a currency). This unit decides whether a free file
exists, in that order; the first subject with one wins, and none at all is the fourth answer. It never chooses a
picture of its own and never shows a news photo: an image says who or what the story is about, or the story has
none.

- **Name → Wikidata item.** First by the English Wikipedia title (it follows redirects and understands a
  disambiguated title such as "Ripple (company)"), then by an exact label or alias in Wikidata's search.
- **Item → Commons file, by kind.** A person must be an instance of human (Q5) and gives its image (P18). A company
  or a symbol must not be human: a company gives its logo (P154), a symbol its logo, else its flag (P41). A claim
  marked deprecated or ended (P582) is skipped; a preferred one comes first.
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
from finiexragengine.types.digest_types import CommonsFile, ImageCensus, ImageSubject, StoryImage

logger = logging.getLogger(__name__)

_WIKIPEDIA = 'https://en.wikipedia.org/w/api.php'
_WIKIDATA = 'https://www.wikidata.org/w/api.php'
_COMMONS = 'https://commons.wikimedia.org/w/api.php'
_THUMB_WIDTH = 250            # a Commons standard thumbnail width, more than twice the tile's image box
_TRIES = 3
_MAX_WAIT_SECONDS = 60.0
_HUMAN = 'Q5'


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
        self._census = ImageCensus()

    def resolve(self, stories: Sequence[Sequence[ImageSubject]]) -> List[Optional[StoryImage]]:
        """One image or None per story, in the stories' order. The census of this call is `census`."""
        self._census = ImageCensus()
        self._ends_at = self._clock() + self._deadline_seconds
        found: List[Optional[StoryImage]] = []
        out_of_time = False
        for subjects in stories:
            image: Optional[StoryImage] = None
            for subject in subjects:
                self._census.lookups += 1
                fresh, cached = self._cache.get(subject.kind, subject.name)
                if fresh:
                    self._census.cache_hits += 1
                    if cached is not None:
                        image = cached
                        break
                    continue
                if out_of_time:
                    continue
                try:
                    image = self._cache.put(subject.kind, subject.name, self._find(subject))
                    if image is not None:
                        self._census.fetched += 1
                except _OutOfTime:
                    out_of_time = True
                    self._census.notes.append(f'image deadline {self._deadline_seconds:.0f}s reached')
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    # A failed lookup is not "no free image": nothing is cached, the next issue asks again.
                    self._census.notes.append(f'image lookup failed: {type(exc).__name__}')
                    logger.warning('[BRIEFING] image lookup for %s %r failed: %s', subject.kind, subject.name,
                                   type(exc).__name__)
                if image is not None:
                    break
            found.append(image)
        self._cache.save()
        return found

    @property
    def census(self) -> ImageCensus:
        return self._census

    # ── the rule ─────────────────────────────────────────────────────────────

    def _find(self, subject: ImageSubject) -> Optional[CommonsFile]:
        """The first item for the name whose kind check passes and which has a free file — or None. The Wikipedia
        title is tried first; Wikidata's search only when that gave nothing, which saves a request a subject."""
        tried: List[str] = []
        for candidates in (self._title_items, self._label_items):
            for item in candidates(subject.name):
                if item in tried:
                    continue
                tried.append(item)
                commons = self._file_for(subject.kind, item)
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

    def _file_for(self, kind: str, item: str) -> Optional[str]:
        human = any(value.get('id') == _HUMAN for value in self._values(item, 'P31'))
        if kind == 'person':
            return next(iter(self._values(item, 'P18')), None) if human else None
        if human:
            return None
        for prop in ('P154',) if kind == 'company' else ('P154', 'P41'):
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
