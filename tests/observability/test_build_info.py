"""Build identity sampling (deploy verification) — it must never be able to break a boot.

The unit answers one question: which code did THIS process import. Everything here is about the two
ways that answer can go wrong — a deployment with no git at all, and a value that describes the
working tree instead of the running process.
"""
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pytest

from finiexragengine.core.observability import build_info
from finiexragengine.types.api_types import BuildInfo


def test_a_repository_yields_a_commit_and_a_clean_or_dirty_verdict() -> None:
    info = build_info.sample_build_info('9.9.9')

    assert info.version == '9.9.9'
    assert info.commit is not None and len(info.commit) >= 7
    assert isinstance(info.dirty, bool)          # a verdict, not "unknown"
    assert info.started_at.tzinfo is not None    # timezone-aware UTC, like every stamp here


def test_no_git_available_yields_nulls_rather_than_an_exception(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A container image or an unpacked archive has no repository. That is not a boot failure."""
    def _no_git(*args: str, **kwargs: object) -> None:
        raise FileNotFoundError('git')
    monkeypatch.setattr(build_info.subprocess, 'run', _no_git)

    info = build_info.sample_build_info('9.9.9')

    assert isinstance(info, BuildInfo)
    assert info.commit is None
    assert info.committed_at is None
    # None, not False: "clean" and "there is no repository here" are different answers, and only
    # one of them means the running code can be matched to a commit.
    assert info.dirty is None
    assert info.version == '9.9.9'


def test_a_failing_git_call_is_not_fatal_either(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not a repository, a broken index, a permission problem — all the same: report nothing."""
    class _Failed:
        returncode = 128
        stdout = ''
        stderr = 'fatal: not a git repository'

    monkeypatch.setattr(build_info.subprocess, 'run', lambda *a, **k: _Failed())

    info = build_info.sample_build_info('9.9.9')

    assert (info.commit, info.committed_at, info.dirty) == (None, None, None)


def test_every_git_call_takes_no_optional_lock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`git status` refreshes the index under `.git/index.lock`; one killed by the timeout leaves the lock behind,
    and every later commit or checkout — a deploy's too — is refused. The sample is read-only: no call may lock."""
    commands = []

    class _Done:
        def __init__(self, stdout: str) -> None:
            self.returncode = 0
            self.stdout = stdout
            self.stderr = ''

    def _run(command: list, **kwargs: object) -> _Done:
        commands.append(command)
        # A commit for `rev-parse`, so the sample goes on to `status` — the call that takes the lock.
        return _Done('abc1234' if 'rev-parse' in command else '')
    monkeypatch.setattr(build_info.subprocess, 'run', _run)
    # The nested repositories are absent on a CI runner and present on a dev or production machine: point both
    # at nothing, so the engine's own `status` is what the test sees on every machine.
    monkeypatch.setattr(build_info, '_PRIVATE_ROOT', tmp_path / 'no_private_layer')
    monkeypatch.setattr(build_info, '_MASCOT_ROOT', tmp_path / 'no_mascot_set')

    build_info.sample_build_info('9.9.9')

    git_calls = [command for command in commands if command[0] == 'git']
    assert any('status' in command for command in git_calls)
    assert all(command[3] == '--no-optional-locks' for command in git_calls)


def test_the_start_time_is_the_sample_time() -> None:
    before = datetime.now(timezone.utc)
    info = build_info.sample_build_info('9.9.9')
    after = datetime.now(timezone.utc)

    assert before <= info.started_at <= after


# --- the shared auth package (finiex_auth) -------------------------------------------------------

class _Distribution:
    """Stands in for an installed distribution: a version and an optional `direct_url.json`."""

    def __init__(self, version: str, direct_url: Optional[str]) -> None:
        self.version = version
        self._direct_url = direct_url

    def read_text(self, name: str) -> Optional[str]:
        return self._direct_url if name == 'direct_url.json' else None


def _installed(monkeypatch: pytest.MonkeyPatch, distribution: Optional[_Distribution]) -> None:
    def _lookup(name: str) -> _Distribution:
        if distribution is None:
            raise build_info.importlib.metadata.PackageNotFoundError(name)
        return distribution
    monkeypatch.setattr(build_info.importlib.metadata, 'distribution', _lookup)


def test_an_editable_auth_package_is_reported_as_editable(monkeypatch: pytest.MonkeyPatch) -> None:
    """The development state no pin watches: a change is live the moment it is saved."""
    _installed(monkeypatch, _Distribution(
        '0.1.0', '{"dir_info": {"editable": true}, "url": "file:///finiex-auth"}'))

    info = build_info.sample_build_info('9.9.9')

    assert (info.auth_package_version, info.auth_package_editable) == ('0.1.0', True)


def test_a_pinned_git_install_is_reported_as_not_editable(monkeypatch: pytest.MonkeyPatch) -> None:
    """The production state: the tag in requirements.txt, installed from the repository."""
    _installed(monkeypatch, _Distribution(
        '0.1.0', '{"url": "https://github.com/dc-deal/finiex-modules-auth.git", '
                 '"vcs_info": {"vcs": "git", "requested_revision": "v0.1.0", "commit_id": "abc"}}'))

    info = build_info.sample_build_info('9.9.9')

    assert (info.auth_package_version, info.auth_package_editable) == ('0.1.0', False)


def test_a_missing_or_unreadable_auth_package_never_breaks_the_sample(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Like every field here: `None` says "not determinable", and nothing raises."""
    _installed(monkeypatch, None)
    info = build_info.sample_build_info('9.9.9')
    assert (info.auth_package_version, info.auth_package_editable) == (None, None)

    _installed(monkeypatch, _Distribution('0.1.0', 'not json'))
    info = build_info.sample_build_info('9.9.9')
    assert (info.auth_package_version, info.auth_package_editable) == ('0.1.0', None)

    _installed(monkeypatch, _Distribution('0.1.0', None))      # from an index: nothing editable
    info = build_info.sample_build_info('9.9.9')
    assert (info.auth_package_version, info.auth_package_editable) == ('0.1.0', False)


def test_the_interpreter_version_is_reported() -> None:
    # 2026-09-30: the dev container ran 3.14.7 and the live host 3.14.2, and nothing said so.
    assert build_info.sample_build_info('0.3.3').python_version == platform.python_version()


@pytest.mark.parametrize('version, implementation, expected', [
    ((3, 14, 0), 'cpython', True),
    ((3, 14, 2), 'cpython', True),                    # what the live host ran
    ((3, 14, 4), 'cpython', True),
    ((3, 14, 5), 'cpython', False),                   # the release that reverted it
    ((3, 14, 7), 'cpython', False),
    ((3, 13, 9), 'cpython', False),
    ((3, 14, 2), 'pypy', False),
])
def test_the_incremental_gc_releases_are_recognised(version: tuple, implementation: str,
                                                    expected: bool) -> None:
    assert build_info.has_incremental_gc(version, implementation) is expected


# --- the private configuration layer -------------------------------------------------------

def _commit_repo(root: Path, content: str) -> str:
    """A throwaway repository with one commit; returns its short hash."""
    root.mkdir(parents=True, exist_ok=True)
    git = ['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@example.test']
    subprocess.run([*git, 'init', '-q'], check=True)
    (root / 'f.txt').write_text(content, encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-q', '-m', 'c'], check=True)
    return subprocess.run([*git, 'rev-parse', '--short', 'HEAD'], check=True,
                          capture_output=True, text=True).stdout.strip()


def test_no_private_layer_reports_nulls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build_info, '_PRIVATE_ROOT', tmp_path / 'configs_private')
    assert build_info._private_layer() == (None, None)


def test_a_plain_private_directory_never_reports_the_public_commit(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The trap this guards: the layer lives INSIDE the public working tree, so `git -C` on a
    # directory that is not its own repository answers for the public one. Reporting that hash as
    # "private" would claim a version of our configuration that does not exist.
    _commit_repo(tmp_path / 'public', 'public')
    plain = tmp_path / 'public' / 'configs_private'
    plain.mkdir()
    monkeypatch.setattr(build_info, '_PRIVATE_ROOT', plain)
    assert build_info._private_layer() == (None, None)


def test_a_private_repository_reports_its_own_commit(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    public = _commit_repo(tmp_path / 'public', 'public')
    private = _commit_repo(tmp_path / 'public' / 'configs_private', 'private')
    monkeypatch.setattr(build_info, '_PRIVATE_ROOT', tmp_path / 'public' / 'configs_private')
    commit, dirty = build_info._private_layer()
    assert (commit, dirty) == (private, False)
    assert commit != public


def test_the_mascot_set_reports_its_own_commit_and_none_where_it_is_not_cloned(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The set is a repository of its own inside the tree (2026-12-20); a plain folder there answers nothing, never
    # the public commit around it.
    public = _commit_repo(tmp_path / 'public', 'public')
    plain = tmp_path / 'public' / 'assets' / 'mascot'
    plain.mkdir(parents=True)
    monkeypatch.setattr(build_info, '_MASCOT_ROOT', plain)
    assert build_info._mascot_set() == (None, None)
    mascot = _commit_repo(tmp_path / 'other' / 'assets' / 'mascot', 'pictures')
    monkeypatch.setattr(build_info, '_MASCOT_ROOT', tmp_path / 'other' / 'assets' / 'mascot')
    assert build_info._mascot_set() == (mascot, False)
    assert mascot != public

