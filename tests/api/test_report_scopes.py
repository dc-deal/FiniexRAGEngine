"""Per-token report scopes (ISSUE_104) — needs a reachable Postgres (skipped otherwise).

A verified consumer is not automatically entitled to every report. Spend belongs to the operator;
feed diagnostics may belong to a collector. So each token declares what it reads, and the surface
honours it in both directions — the listing shows only what the caller can fetch, and the fetch
refuses what the listing did not show.

The rule these tests exist to keep: **access is granted by writing a name down, never by omission.**
"""
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from finiex_auth.grant_auth import build_grant_dependency
from finiex_auth.route_walk import assert_no_identity_route_is_ungated
from finiex_auth.token_registry import TokenRegistry

from finiexragengine.api.api_app import _build_protected_router
from finiexragengine.api.endpoints.archive_router import build_archive_router
from finiexragengine.api.endpoints.briefing_router import build_briefing_router
from finiexragengine.api.endpoints.mail_router import build_mail_router
from finiexragengine.api.endpoints.package_router import build_package_routers
from finiexragengine.api.endpoints.report_router import build_report_router
from finiexragengine.api.endpoints.stream_router import build_stream_router
from finiexragengine.configuration.app_config_manager import AppConfigManager
from finiexragengine.configuration.app_config_view import AppConfigView
from finiexragengine.configuration.source_set_config_view import SourceSetConfigView
from finiexragengine.core.pipeline.pipeline_registry import PipelineRegistry
from finiexragengine.core.outcome.outcome_exporter import OutcomeArchiveExporter
from finiexragengine.core.outcome.outcome_store import OutcomeStore
from finiexragengine.core.outcome.stream_dispatcher import StreamDispatcher
from finiexragengine.core.outcome.stream_replay import StreamReplay
from finiexragengine.core.packages.package_ledger import PackageLedger
from finiexragengine.core.packages.package_schedule import PackageSchedule
from finiexragengine.core.packages.package_store import PackageStore
from finiexragengine.types.config_types.app_config_types import PackagesConfig, StreamConfig
from finiexragengine.types.config_types.app_config_types import ApiConfig

_NARROW = 'narrow-consumer-token'
_WIDE = 'wide-consumer-token'


def _pipelines() -> PipelineRegistry:
    manager = AppConfigManager()
    registry = PipelineRegistry(manager.get_pipelines_dir(), manager.get_user_pipelines_dir())
    registry.load()
    return registry


def _app(clean_db: str) -> FastAPI:
    """The whole surface as `create_app` assembles it: one registry, guard plus reports.

    The registry is constructed directly rather than through `load_token_registry`, because the
    suite sets `FINIEX_API_TOKENS` for every test and **the environment wins** — resolution
    precedence is `test_api_auth.py`'s subject, and letting it apply here would quietly replace the
    scoped tokens these tests are about with an unscoped one.
    """
    api_config = ApiConfig(tokens={
        'ide': {'token': _NARROW, 'grants': ['reports:source_health', 'reports:breaking'],
                'note': 'Testing IDE'},
        'claude-dev': {'token': _WIDE, 'grants': ['*'], 'note': 'assistant'}})
    tokens = TokenRegistry(api_config.tokens)
    app = FastAPI()
    app.include_router(_build_protected_router(
        _pipelines(), api_config, tokens,
        extra_routers=[build_report_router(clean_db, AppConfigManager(), tokens)]))
    return app


@pytest.fixture
def client(clean_db: str) -> TestClient:
    return TestClient(_app(clean_db))


def _as(token: str) -> dict:
    return {'Authorization': f'Bearer {token}'}


def test_the_listing_shows_only_what_this_caller_can_fetch(client: TestClient) -> None:
    """Otherwise every scope becomes a discovery of a 403."""
    narrow = {e['name'] for e in client.get('/v1/reports', headers=_as(_NARROW)).json()['reports']}
    wide = {e['name'] for e in client.get('/v1/reports', headers=_as(_WIDE)).json()['reports']}

    assert narrow == {'source_health', 'breaking'}
    assert 'cost' in wide and narrow < wide


def test_the_config_catalog_shows_only_what_this_caller_may_read(clean_db: str) -> None:
    """The same rule one surface over (2026-09-08): a listing never advertises a 403.

    Built through `_build_protected_router` rather than the config router alone, because the filter
    reads `request.state.consumer` — which the bearer layer sets. A standalone router sees no
    consumer, permits everything, and would make this assertion vacuous.
    """
    api_config = ApiConfig(tokens={
        'ide': {'token': _NARROW, 'grants': ['configs:source_sets'], 'note': 'Testing IDE'},
        'claude-dev': {'token': _WIDE, 'grants': ['*'], 'note': 'assistant'}})
    tokens = TokenRegistry(api_config.tokens)
    manager = AppConfigManager()
    views = {'app': AppConfigView(manager),
             'source_sets': SourceSetConfigView(manager.build_source_set_registry())}
    app = FastAPI()
    app.include_router(_build_protected_router(_pipelines(), api_config, tokens,
                                               config_views=views))
    client = TestClient(app)

    narrow = client.get('/v1/configs', headers=_as(_NARROW)).json()['configs']
    wide = client.get('/v1/configs', headers=_as(_WIDE)).json()['configs']

    assert [entry['name'] for entry in narrow] == ['source_sets']
    assert {entry['name'] for entry in wide} == {'app', 'source_sets'}
    # And the document itself is refused, not merely hidden from the listing.
    assert client.get('/v1/configs/app', headers=_as(_NARROW)).status_code == 403
    assert client.get('/v1/configs/app', headers=_as(_WIDE)).status_code == 200


def test_a_report_outside_the_scope_is_refused_and_the_refusal_is_debuggable(
        client: TestClient) -> None:
    """403, not 404: the report exists, and a partner who can read the documentation gains nothing
    from us pretending otherwise — while a denial they can debug saves a round of questions."""
    response = client.get('/v1/reports/cost', headers=_as(_NARROW))

    assert response.status_code == 403
    detail = response.json()['detail']
    assert 'ide' in detail                       # who they are
    assert 'source_health' in detail             # what they may read instead


def test_a_report_inside_the_scope_answers(client: TestClient) -> None:
    assert client.get('/v1/reports/source_health', headers=_as(_NARROW)).status_code == 200


def test_the_wildcard_reads_everything(client: TestClient) -> None:
    assert client.get('/v1/reports/cost', headers=_as(_WIDE)).status_code == 200
    assert client.get('/v1/reports/source_health', headers=_as(_WIDE)).status_code == 200


def test_a_scoped_caller_cannot_tell_an_unknown_report_from_a_forbidden_one(
        client: TestClient) -> None:
    """Authorisation runs before resolution, so a scoped caller gets 403 either way.

    That is deliberate: answering 404 for a name they are not entitled to anyway would turn the
    endpoint into an existence oracle — probe a name, read the status, learn whether we have such a
    report. It is the same reasoning as the identical 401 body for every credential failure.

    The catalog listing already tells each caller exactly what exists *for them*, so nothing useful
    is withheld; what is withheld is the ability to enumerate what does not.
    """
    assert client.get('/v1/reports/no_such_report', headers=_as(_NARROW)).status_code == 403


def test_a_caller_entitled_to_everything_still_gets_404_for_a_typo(client: TestClient) -> None:
    """Absence is informative only to someone entitled to the thing that is absent."""
    assert client.get('/v1/reports/no_such_report', headers=_as(_WIDE)).status_code == 404


def test_an_unauthenticated_call_never_reaches_the_scope_check(client: TestClient) -> None:
    assert client.get('/v1/reports/source_health').status_code == 401
    assert client.get('/v1/reports').status_code == 401


# --- the configuration side ------------------------------------------------------------------

def test_a_token_must_declare_what_it_reads() -> None:
    """The mandatory field is the whole point: a default would be a grant nobody wrote down."""
    with pytest.raises(Exception) as excinfo:
        ApiConfig(tokens={'ide': {'token': 'x'}})

    assert 'grants' in str(excinfo.value)


def test_the_old_bare_string_form_is_refused_with_the_shape_that_replaces_it() -> None:
    """Absorbing it as '*' would reinstate by-omission access for exactly the entries nobody has
    looked at in a while."""
    with pytest.raises(Exception) as excinfo:
        ApiConfig(tokens={'ide': 'a-bare-token'})

    message = str(excinfo.value)
    assert 'ide' in message and '"grants": ["*"]' in message


def test_an_environment_supplied_token_reads_everything() -> None:
    """`FINIEX_API_TOKENS="name:token"` has nowhere to put a scope, and that path exists for a
    container or CI — environments this project owns rather than hands to a consumer."""
    registry = TokenRegistry({'ci': 'a-plain-token'})

    assert registry.grants_of('ci') == '*'
    assert registry.may('ci', 'reports:cost') is True


def test_an_unknown_consumer_is_denied_rather_than_defaulted() -> None:
    """Reaching this with a name the registry does not hold is a bug, and a bug must not grant."""
    registry = TokenRegistry({'ide': 'x'})

    assert registry.may('nobody', 'reports:source_health') is False


def test_an_empty_scope_reads_nothing(clean_db: str) -> None:
    """A token can exist and be allowed nothing — useful for one that only calls /latest.

    Holding nothing on `reports`, it is refused the listing itself rather than handed an empty one:
    the floor `finiex_auth` puts under every collection route, so a listing that forgot to filter
    would still leak nothing to it.
    """
    api_config = ApiConfig(tokens={'signals': {'token': 'signals-token',
                                              'grants': ['pipelines:*']}})
    tokens = TokenRegistry(api_config.tokens)      # direct, for the reason in `_app`
    app = FastAPI()
    app.include_router(_build_protected_router(
        _pipelines(), api_config, tokens,
        extra_routers=[build_report_router(clean_db, AppConfigManager(), tokens)]))
    client = TestClient(app)

    listing = client.get('/v1/reports', headers=_as('signals-token'))
    assert listing.status_code == 403
    assert listing.json()['detail'] == ("token 'signals' holds nothing on 'reports' · holds: "
                                        'pipelines:*')
    assert client.get('/v1/reports/source_health',
                      headers=_as('signals-token')).status_code == 403
    # ...but the signal path it exists for is untouched.
    assert client.get('/v1/pipelines', headers=_as('signals-token')).status_code == 200


def test_no_route_with_an_identity_segment_is_ungated(clean_db: str, tmp_path) -> None:
    """The structural guarantee, asserted behaviourally rather than by introspection.

    The surface half of a grant is declared per router (`Security(..., scopes=['reports'])`), which
    is the one thing this design can forget: a router mounted without it would be reachable by any
    authenticated consumer. So instead of trusting the declaration, this walks every registered
    route that carries an identity segment and asserts a token holding **nothing** is refused.

    A new router without a declared surface fails here, in the suite, rather than in production —
    the same shape as ISSUE_98's test that a route added later inherits the bearer dependency.
    """
    api_config = ApiConfig(tokens={'empty': {'token': 'holds-nothing', 'grants': []}})
    tokens = TokenRegistry(api_config.tokens)
    app = FastAPI()
    # Every domain router that carries an identity segment belongs in this app, or the walk below
    # cannot see it. The stream (ISSUE_9) is the newest one, and it is the reason its address is
    # `/v1/stream/{pipeline_id}` rather than `?pipeline=`: a query-parameter route would be
    # authenticated, ungated, and invisible to exactly this test.
    store = OutcomeStore(clean_db)
    stream_config = StreamConfig()
    packages_config = PackagesConfig(enabled=True, output_dir=str(tmp_path))
    _open_packages, gated_packages = build_package_routers(
        store=PackageStore(tmp_path), ledger=PackageLedger(tmp_path),
        schedule=PackageSchedule(tmp_path, packages_config, lambda: []), config=packages_config,
        tokens=tokens, loop_status=lambda: {}, heartbeat_status=lambda: {}, packer={}, public_names={})
    app.include_router(_build_protected_router(
        _pipelines(), api_config, tokens,
        extra_routers=[
            build_report_router(clean_db, AppConfigManager(), tokens),
            build_stream_router(
                StreamDispatcher(store, clean_db),
                StreamReplay(store, stream_config.replay_window_hours),
                _pipelines(), stream_config, build_grant_dependency(tokens)),
            build_archive_router(OutcomeArchiveExporter(clean_db), _pipelines(),
                                 build_grant_dependency(tokens)),
            build_mail_router(tokens, ['newsletter_a'], None, lambda: []),
            gated_packages,
            build_briefing_router({'morning': tmp_path / 'briefings'}, build_grant_dependency(tokens)),
        ]))
    client = TestClient(app)

    # The walk itself lives in `finiex_auth`, shared with the Testing IDE; which routes this app
    # is meant to have stays here. Named rather than merely swept: a router dropping out of the
    # app would leave the walk green while the surface it gated went unreachable. Both 2026-09-08
    # surfaces are listed for that reason — `configs` mounts with an empty view map here, and
    # must still be gated.
    walked = assert_no_identity_route_is_ungated(
        app, client, _as('holds-nothing'),
        required=[('/v1/logs/{name}', 'get'), ('/v1/configs/{name}', 'get'),
                  ('/v1/diagnose/{name}', 'get'),
                  # 2026-09-22: the live console's state for a remote viewer (ISSUE_126). Mounted
                  # even with no provider — a route that vanishes with a boot mode is one this
                  # walk cannot see, and an ungated one would hand the panel to any valid token.
                  ('/v1/dashboard/{name}', 'get'),
                  # 2026-11-03: the e-mail sources' status (#138), `mail:status`.
                  ('/v1/mail/{name}', 'get'),
                  # 2026-11-12: signal packages (testingide#120) — a manifest and its zip behind
                  # `packages:<id>`, a receipt behind `receipts:<id>`, a schedule change behind
                  # `package_schedule:<id>`. The receipt is a POST: refused before its body is read.
                  ('/v1/packages/{package_id}', 'get'), ('/v1/packages/{package_id}/zip', 'get'),
                  ('/v1/packages/{package_id}/receipt', 'post'),
                  ('/v1/packages/schedule/{special_id}', 'delete'),
                  # 2026-09-13: the series beyond the replay window — the same `pipelines:<id>`
                  # grant as `/latest`, so a token holding nothing must be refused here too.
                  ('/v1/pipelines/{pipeline_id}/archive', 'get'),
                  ('/v1/pipelines/{pipeline_id}/archive/days', 'get'),
                  # 2026-12-19: a briefing's kept issues, behind `briefings:<id>` — newsletter content.
                  ('/v1/briefings/{briefing_id}/issues', 'get'),
                  ('/v1/briefings/{briefing_id}/issues/{name}', 'get')],
        # Any value will do: the grant is refused before the name is resolved, which is the point.
        fill=lambda name: 'crypto_sentiment' if name == 'pipeline_id' else 'source_health')
    assert len(walked) >= 3
