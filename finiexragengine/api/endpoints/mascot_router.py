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
"""
import hashlib
import json
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

# The documents beside the pictures a consumer may read: the asset index in prose and the character card.
_DOCUMENTS = {'INDEX.md': 'text/markdown; charset=utf-8', 'PERSONA.md': 'text/markdown; charset=utf-8'}


def build_mascot_router(directory: Path) -> APIRouter:
    """Serve the mascot directory's index and the files it lists. A directory without an index serves 404s."""
    router = APIRouter(prefix='/v1', tags=['mascot'])
    index: Dict[str, Any] = {}
    files: Dict[str, str] = {}                      # served name → media type
    try:
        index = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        index = {}
    for asset in index.get('assets', []):
        path = directory / asset.get('file', '')
        if asset.get('file') and path.is_file():
            asset['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            files[asset['file']] = 'image/png'
    for name, media in _DOCUMENTS.items():
        if (directory / name).is_file():
            files[name] = media

    @router.get('/mascot')
    def mascot() -> Dict[str, Any]:
        """The mascot's index: the persona (name, version, palette), the vocabulary (categories, emotions,
        tones) and every picture with its category, emotion, moment, size and `sha256`."""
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
