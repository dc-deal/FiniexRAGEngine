"""`GET /v1/mascot` and `/v1/mascot/file` (2026-12-19): the park's mascot, open — its index with a hash per picture,
and only the files the index lists."""
import hashlib
import json
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finiexragengine.api.endpoints.mascot_router import build_mascot_router

_ASSETS = Path(__file__).resolve().parents[2] / 'assets' / 'mascot'
# The published set is its own repository, cloned into `assets/mascot/` (2026-12-20): where it is not cloned, the tests
# that read it are skipped, and where it is, every file it lists must be there.
_PUBLISHED = pytest.mark.skipif(not (_ASSETS / 'index.json').is_file(),
                                reason='the mascot set is not cloned into assets/mascot')


def _client(directory: Path) -> TestClient:
    app = FastAPI()
    app.include_router(build_mascot_router(directory))
    return TestClient(app)


def _set(directory: Path) -> Path:
    (directory / 'emotes').mkdir(parents=True)
    (directory / 'emotes' / 'coffee.png').write_bytes(b'coffee-bytes')
    (directory / 'secret.txt').write_text('not listed', encoding='utf-8')
    (directory / 'PERSONA.md').write_text('# Kit — character card\n', encoding='utf-8')
    index = {'persona': {'name': 'Kit'}, 'assets': [
        {'id': 'emotes.coffee', 'file': 'emotes/coffee.png', 'category': 'emote', 'emotion': 'calm'},
        {'id': 'emotes.gone', 'file': 'emotes/gone.png', 'category': 'emote', 'emotion': 'joy'}]}
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    return directory


def test_the_index_carries_a_hash_per_picture_and_a_listed_file_is_served_with_it_as_its_etag(tmp_path):
    client = _client(_set(tmp_path))
    index = client.get('/v1/mascot').json()
    coffee, gone = index['assets']
    assert coffee['sha256'] == hashlib.sha256(b'coffee-bytes').hexdigest() and 'sha256' not in gone
    picture = client.get('/v1/mascot/file', params={'name': 'emotes/coffee.png'})
    assert picture.status_code == 200 and picture.content == b'coffee-bytes'
    assert picture.headers['content-type'] == 'image/png' and picture.headers['etag'] == f'"{coffee["sha256"]}"'
    assert 'max-age' in picture.headers['cache-control']
    card = client.get('/v1/mascot/file', params={'name': 'PERSONA.md'})
    assert card.headers['content-type'].startswith('text/markdown') and card.text.startswith('# Kit')


def test_the_set_is_counted_at_boot_and_a_missing_or_changed_file_is_a_warning(tmp_path, caplog):
    directory = _set(tmp_path)
    with caplog.at_level(logging.INFO, logger='finiexragengine.api.endpoints.mascot_router'):
        census = _client(directory).get('/v1/mascot').json()['census']
    assert census == {'listed': 2, 'served': 1, 'missing': 1, 'changed': 0}
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ('WARNING', '[MASCOT] 2 listed · 1 served · 1 missing · 0 changed · missing: emotes/gone.png')]
    # A file from another cut: served with its own hash, and counted.
    index = json.loads((directory / 'index.json').read_text(encoding='utf-8'))
    index['assets'] = index['assets'][:1]
    index['assets'][0]['sha256'] = hashlib.sha256(b'an earlier cut').hexdigest()
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    caplog.clear()
    with caplog.at_level(logging.INFO, logger='finiexragengine.api.endpoints.mascot_router'):
        client = _client(directory)
    served = client.get('/v1/mascot').json()
    assert served['census'] == {'listed': 1, 'served': 1, 'missing': 0, 'changed': 1}
    assert served['assets'][0]['sha256'] == hashlib.sha256(b'coffee-bytes').hexdigest()
    assert caplog.records[0].getMessage().endswith('· 1 changed · changed: emotes/coffee.png')
    # Nothing missing, nothing changed: one line at INFO.
    index['assets'][0]['sha256'] = hashlib.sha256(b'coffee-bytes').hexdigest()
    (directory / 'index.json').write_text(json.dumps(index), encoding='utf-8')
    caplog.clear()
    with caplog.at_level(logging.INFO, logger='finiexragengine.api.endpoints.mascot_router'):
        _client(directory)
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ('INFO', '[MASCOT] 1 listed · 1 served · 0 missing · 0 changed')]


def test_a_file_the_index_does_not_list_is_404_whatever_the_path_says(tmp_path):
    client = _client(_set(tmp_path))
    for name in ('secret.txt', 'index.json', '../index.json', 'emotes/gone.png', 'emotes/../secret.txt', 'INDEX.md'):
        assert client.get('/v1/mascot/file', params={'name': name}).status_code == 404, name
    assert client.get('/v1/mascot/file').status_code == 422                     # the name is required
    assert _client(tmp_path / 'nothing').get('/v1/mascot').status_code == 404    # no set on this installation


@_PUBLISHED
def test_the_published_set_is_served_whole():
    client = _client(_ASSETS)
    index = client.get('/v1/mascot').json()
    assert index['persona']['name'] == 'Pip' and all(asset.get('sha256') for asset in index['assets'])
    listed = len(index['assets'])
    assert index['census'] == {'listed': listed, 'served': listed, 'missing': 0, 'changed': 0}
    for asset in index['assets']:
        assert client.get('/v1/mascot/file', params={'name': asset['file']}).status_code == 200, asset['file']
    assert any(asset['file'].startswith('emoji/pipette/') for asset in index['assets'])
    for document in ('INDEX.md', 'PERSONA.md', 'PERSONA_PIPETTE.md', 'LICENSE.md'):
        assert client.get('/v1/mascot/file', params={'name': document}).status_code == 200, document
