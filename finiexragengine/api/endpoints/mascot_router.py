"""`GET /v1/mascot` and `GET /v1/mascot/file?name=…` — the park's mascot: its index, its pictures, its card. Open.

**Why open.** A service without a grant may describe itself (the tenant rule, 2026-10-19: health, build,
contract, static vocabularies). The mascot is how the service presents itself — the same for every caller,
static, and published to everyone anyway — so the viewer's help panel or a sibling's page can
show it without holding a token. What an installation holds or does stays behind a grant.

**No identity segment.** The file is named by a query parameter, not a path segment: every route with a path
parameter is an identity route and must be gated (`finiex_auth.route_walk`), and this one addresses nothing an
installation owns. A file is served only when the index lists it, so no path is ever built from the request.

The index is the directory's own `index.json` (`assets/mascot/`, the set's own repository cloned into the tree and
pulled with every deploy; its format in `INDEX.md`), served with a `sha256` per file added, computed once when the
router is built: a consumer caches a picture by its hash and fetches it again only when the hash moves — a new set
is a deploy away, never a manual upload.

**The census** (2026-12-20). The set arrives by its own pull, so the router counts it once at boot — listed, served,
missing, and changed (a file whose hash is not the one the cutter wrote into the index: a picture from another cut)
— logs it as one `[MASCOT]` line, a warning when anything is missing or changed, and serves it as `census` beside
the index. A missing file is left out of the served files; a changed one is served with its own hash.
"""
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

logger = logging.getLogger(__name__)

# The documents beside the pictures a consumer may read: the asset index in prose, the character cards and the rights.
_MARKDOWN = 'text/markdown; charset=utf-8'
_DOCUMENTS = {'INDEX.md': _MARKDOWN, 'PERSONA.md': _MARKDOWN, 'PERSONA_PIPETTE.md': _MARKDOWN, 'LICENSE.md': _MARKDOWN}
_NAMED = 3                                          # missing or changed files named in the log line


def build_mascot_router(directory: Path) -> APIRouter:
    """Serve the mascot directory's index and the files it lists. A directory without an index serves 404s."""
    router = APIRouter(prefix='/v1', tags=['mascot'])
    index: Dict[str, Any] = {}
    files: Dict[str, str] = {}                      # served name → media type
    try:
        index = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        index = {}
    missing: List[str] = []
    changed: List[str] = []
    listed = [asset for asset in index.get('assets', []) if asset.get('file')]
    for asset in listed:
        path = directory / asset['file']
        if not path.is_file():
            missing.append(asset['file'])
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if asset.get('sha256') and asset['sha256'] != digest:
            changed.append(asset['file'])
        asset['sha256'] = digest
        files[asset['file']] = 'image/png'
    for name, media in _DOCUMENTS.items():
        if (directory / name).is_file():
            files[name] = media
    if not index:
        logger.warning('[MASCOT] no set in %s — /v1/mascot answers 404 (the set is its own repository, cloned there)',
                       directory)
    else:
        index['census'] = {'listed': len(listed), 'served': len(listed) - len(missing), 'missing': len(missing),
                           'changed': len(changed)}
        line = ' · '.join(f'{count} {state}' for state, count in index['census'].items())
        named = ''.join(f' · {state}: {", ".join(names[:_NAMED])}{" …" if len(names) > _NAMED else ""}'
                        for state, names in (('missing', missing), ('changed', changed)) if names)
        (logger.warning if missing or changed else logger.info)('[MASCOT] %s%s', line, named)

    @router.get('/mascot')
    def mascot() -> Dict[str, Any]:
        """The mascot's index: the persona (name, version, palette), the characters, the rights, the vocabulary
        (categories, emotions, tones), every picture with its category, character, emotion, moment, size and
        `sha256` — and the census of the files counted at boot."""
        if not index:
            raise HTTPException(status_code=404, detail='no mascot on this installation')
        return index

    @router.get('/mascot/file')
    def mascot_file(name: str = Query(..., description="a file the index lists, e.g. 'emotes/coffee.png', "
                                                       "or 'PERSONA.md'")) -> FileResponse:
        """One picture or document of the set, by the name the index gives it."""
        media = files.get(name)
        if media is None:
            raise HTTPException(status_code=404, detail=f'the mascot has no file named {name!r}')
        etag = next((asset['sha256'] for asset in index.get('assets', []) if asset.get('file') == name), None)
        headers = {'Cache-Control': 'public, max-age=86400'}
        if etag:
            headers['ETag'] = f'"{etag}"'
        return FileResponse(directory / name, media_type=media, headers=headers)

    return router
