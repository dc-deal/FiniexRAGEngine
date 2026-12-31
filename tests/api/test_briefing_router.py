"""`GET /v1/briefings/{briefing_id}/issues` and `…/issues/{name}` (2026-12-19): a briefing's kept issues behind
`briefings:<id>` — the listing names only issue files, and only a listed file is served."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from finiex_auth.grant_auth import build_grant_dependency
from finiex_auth.token_registry import TokenRegistry

from finiexragengine.api.api_app import _build_protected_router
from finiexragengine.api.endpoints.briefing_router import build_briefing_router
from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.core.pipeline.pipeline_registry import PipelineRegistry
from finiexragengine.types.config_types.app_config_types import ApiConfig


def _client(directory: Path) -> TestClient:
    api_config = ApiConfig(tokens={
        'reader': {'token': 'reader-token', 'grants': ['briefings:morning']},
        'all': {'token': 'all-token', 'grants': ['*']},
        'other': {'token': 'other-token', 'grants': ['mail:status']}})
    tokens = TokenRegistry(api_config.tokens)
    manager = AppConfigManager()
    registry = PipelineRegistry(manager.get_pipelines_dir(), manager.get_user_pipelines_dir())
    registry.load()
    app = FastAPI()
    # Mounted the way the app mounts it: behind the bearer check, the grant per briefing.
    app.include_router(_build_protected_router(registry, api_config, tokens, extra_routers=[
        build_briefing_router({'morning': directory, 'evening': directory / 'absent'},
                              build_grant_dependency(tokens))]))
    return TestClient(app)


def _kept(directory: Path) -> Path:
    directory.mkdir(parents=True)
    for name in ('issue_2026-12-17_0600.html', 'issue_2026-12-17_0600.json', 'issue_2026-12-18_0600.html',
                 'issue_2026-12-18_0600.json', 'issue_2026-12-18_1412.html'):
        (directory / name).write_text(f'<p>{name}</p>', encoding='utf-8')
    (directory / 'state.json').write_text('{"last_issue": "2026-12-18"}', encoding='utf-8')
    (directory / 'issue_draft.html').write_text('x', encoding='utf-8')
    (directory / 'image_cache').mkdir()
    return directory


def _get(client: TestClient, path: str, token: str = 'reader-token', **params: str):
    return client.get(path, params=params, headers={'Authorization': f'Bearer {token}'})


def test_the_listing_names_the_kept_issue_files_newest_first_inside_the_dates_asked_for(tmp_path):
    client = _client(_kept(tmp_path / 'morning'))
    listing = _get(client, '/v1/briefings/morning/issues').json()
    assert listing['briefing_id'] == 'morning'
    assert [entry['name'] for entry in listing['issues']] == [
        'issue_2026-12-18_1412.html', 'issue_2026-12-18_0600.json', 'issue_2026-12-18_0600.html',
        'issue_2026-12-17_0600.json', 'issue_2026-12-17_0600.html']
    assert listing['issues'][0] | {'bytes': 0} == {'name': 'issue_2026-12-18_1412.html', 'issue_date': '2026-12-18',
                                                   'slot': '14:12', 'kind': 'html', 'bytes': 0}
    one_day = _get(client, '/v1/briefings/morning/issues', **{'from': '2026-12-17', 'to': '2026-12-17'}).json()
    assert {entry['issue_date'] for entry in one_day['issues']} == {'2026-12-17'}
    assert _get(client, '/v1/briefings/evening/issues', token='all-token').json()['issues'] == []   # nothing kept yet


def test_a_listed_file_is_served_and_anything_else_is_404(tmp_path):
    client = _client(_kept(tmp_path / 'morning'))
    page = _get(client, '/v1/briefings/morning/issues/issue_2026-12-18_0600.html')
    assert page.status_code == 200 and page.headers['content-type'].startswith('text/html')
    record = _get(client, '/v1/briefings/morning/issues/issue_2026-12-18_0600.json')
    assert record.headers['content-type'] == 'application/json'
    for name in ('state.json', 'issue_draft.html', 'image_cache', 'issue_2026-12-19_0600.html', '..%2Fstate.json'):
        assert _get(client, f'/v1/briefings/morning/issues/{name}').status_code == 404, name
    assert _get(client, '/v1/briefings/nightly/issues', token='all-token').status_code == 404


def test_the_grant_names_the_briefing(tmp_path):
    client = _client(_kept(tmp_path / 'morning'))
    assert _get(client, '/v1/briefings/evening/issues').status_code == 403      # granted `morning` only
    assert _get(client, '/v1/briefings/morning/issues', token='other-token').status_code == 403
    assert _get(client, '/v1/briefings/morning/issues', token='not-a-token').status_code == 401
