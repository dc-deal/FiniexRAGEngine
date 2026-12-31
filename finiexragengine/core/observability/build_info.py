"""Which code a running process actually loaded — sampled once, at startup.

`version` in `app_config.json` moves only when a roadmap batch ships, so between two tags every
deploy of this engine looks identical from the outside. Answering "is the fix I just deployed the
one that is running?" then means inferring it from behaviour, which is exactly the guess this unit
removes.

**Sampled at startup, never per request** — this is the whole design, not an optimisation. A
`git rev-parse` at request time describes the working tree *now*, not the code the process imported.
The deploy order on the live host is stop -> pull -> `pip install -r requirements.txt` -> migrate ->
start, and the failure this field exists to catch is the deviation from it: pulled, restart
forgotten. A per-request read would then report the NEW hash while the OLD code serves — the field
would lie precisely in its one real case.

Never fatal. A deployment without git (a container image, an unpacked archive) yields `None`, which
reads as "not determinable here" rather than stopping a boot over a diagnostic nicety.
"""
import importlib.metadata
import json
import logging
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from finiexragengine.types.api_types import BuildInfo

logger = logging.getLogger(__name__)

# The repository root, resolved from this file rather than from the working directory: a service
# started by NSSM has whatever CWD the service manager gave it.
_REPO_ROOT = Path(__file__).resolve().parents[3]
# The private configuration layer, its own repository inside the working tree (gitignored by this
# one). Only ever asked when it carries its own `.git`: a plain directory there would make
# `git -C` answer for the PUBLIC repository it sits in, and report the public commit as ours.
_PRIVATE_ROOT = _REPO_ROOT / 'configs_private'
# The mascot set (2026-12-20): its own repository too, cloned into the tree and gitignored by this one — the pictures
# are large and grow by rounds, so they stay out of the engine's history.
_MASCOT_ROOT = _REPO_ROOT / 'assets' / 'mascot'
# Sampled once at boot. A status on a slow mount takes seconds — 2 to 10 on the dev container's drive, mounted
# from the host (measured 2026-12-22), most of it the index refresh — and one cut off reports `dirty` as unknown.
_TIMEOUT_SECONDS = 20


def _git(*args: str, root: Path = _REPO_ROOT) -> Optional[str]:
    """One git command against a repository root — `None` on any failure, and never a raise.

    `--no-optional-locks`: `git status` otherwise refreshes the index under `.git/index.lock`, and a status cut
    off by the timeout below is killed holding it — the lock stays behind and refuses every later commit and
    checkout, the deploy's included (reproduced 2026-12-22: 4 of 8 kills near the end left it; none with the
    flag). A read-only sample must never take a lock."""
    command: List[str] = ['git', '-C', str(root), '--no-optional-locks', *args]
    try:
        completed = subprocess.run(command, capture_output=True, text=True,
                                   timeout=_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        # No git binary, or it hung. Diagnostics must not be able to break a boot.
        logger.debug('[BUILD] %s unavailable (%s)', ' '.join(args), exc)
        return None
    if completed.returncode != 0:
        logger.debug('[BUILD] %s failed rc=%d', ' '.join(args), completed.returncode)
        return None
    return completed.stdout.strip()


def _auth_package() -> Tuple[Optional[str], Optional[bool]]:
    """The installed `finiex_auth` version, and whether it is an EDITABLE install (PEP 610).

    The shared auth package is pinned by tag in `requirements.txt` — except in development, where it
    is installed editable from a mounted checkout. That is the one state no pin watches: a change is
    live the moment it is saved, with no tag, no bump and no commit. Reporting it beside the commit
    is what lets a run say which auth code it ran under; the Testing IDE records the same, by
    agreement.

    `None, None` when the package is not installed at all — never a raise, for the same reason as
    every other field here.
    """
    try:
        distribution = importlib.metadata.distribution('finiex-auth')
    except importlib.metadata.PackageNotFoundError:
        return None, None
    raw = distribution.read_text('direct_url.json')
    if not raw:
        return distribution.version, False          # installed from an index: nothing editable
    try:
        editable = bool(json.loads(raw).get('dir_info', {}).get('editable', False))
    except ValueError:
        return distribution.version, None           # present but unreadable: say so, do not guess
    return distribution.version, editable


def _nested_repository(root: Path) -> Tuple[Optional[str], Optional[bool]]:
    """A repository cloned inside the working tree: its commit and dirty flag — `(None, None)` unless the directory
    carries its own `.git`."""
    if not (root / '.git').exists():
        return None, None
    commit = _git('rev-parse', '--short', 'HEAD', root=root)
    if commit is None:
        return None, None
    status = _git('status', '--porcelain', root=root)
    return commit, (status != '') if status is not None else None


def _private_layer() -> Tuple[Optional[str], Optional[bool]]:
    """The private layer's commit and dirty flag — `(None, None)` unless it is its own repository."""
    return _nested_repository(_PRIVATE_ROOT)


def _mascot_set() -> Tuple[Optional[str], Optional[bool]]:
    """The mascot set's commit and dirty flag — `(None, None)` unless it is cloned here."""
    return _nested_repository(_MASCOT_ROOT)


def has_incremental_gc(version_info: Tuple[int, ...], implementation: str = 'cpython') -> bool:
    """True for the CPython releases that shipped the incremental garbage collector: 3.14.0–3.14.4.

    3.14.5 reverted it after production reports of cyclic garbage piling up in long-running
    processes. This engine is one: on 3.14.2 the per-poll TLS contexts grew it to 7 GB and froze it
    for 10–18 min every ~6 h (2026-09-27..30). A pure predicate so the boot warning is testable.
    """
    return (implementation == 'cpython' and tuple(version_info[:2]) == (3, 14)
            and version_info[2] <= 4)


def sample_build_info(version: str) -> BuildInfo:
    """Read the build identity once. Call at startup and hold the result.

    Holding it is the caller's job rather than a cache in here, so that "sampled at startup" is
    visible at the call site instead of being a property one has to know about this module.
    """
    commit = _git('rev-parse', '--short', 'HEAD')
    committed_raw = _git('log', '-1', '--format=%cI') if commit else None
    # `--porcelain` prints one line per changed path and nothing at all for a clean tree, so the
    # empty string is the signal. Kept distinct from None: "clean" and "no git here" are different
    # answers, and only one of them means the deploy can be trusted to match a commit.
    status = _git('status', '--porcelain') if commit else None
    auth_version, auth_editable = _auth_package()
    private_commit, private_dirty = _private_layer()
    mascot_commit, mascot_dirty = _mascot_set()
    info = BuildInfo(
        version=version,
        commit=commit,
        committed_at=datetime.fromisoformat(committed_raw) if committed_raw else None,
        dirty=(status != '') if status is not None else None,
        auth_package_version=auth_version,
        auth_package_editable=auth_editable,
        python_version=platform.python_version(),
        private_commit=private_commit,
        private_dirty=private_dirty,
        mascot_commit=mascot_commit,
        mascot_dirty=mascot_dirty,
        started_at=datetime.now(timezone.utc))
    auth = (f' · finiex_auth {auth_version}' + (' (EDITABLE)' if auth_editable else '')
            if auth_version else ' · finiex_auth NOT INSTALLED')
    python = f' · python {info.python_version}'
    if mascot_commit is not None:
        python = (f' · mascot {mascot_commit}' + (' (DIRTY)' if mascot_dirty else '')) + python
    if private_commit is not None:
        python = (f' · private {private_commit}' + (' (DIRTY)' if private_dirty else '')) + python
    if commit is None:
        logger.info('[BUILD] version %s · commit not determinable (no git repository here)%s%s',
                    version, python, auth)
    else:
        logger.info('[BUILD] version %s · commit %s%s%s%s', version, commit,
                    ' · WORKING TREE DIRTY' if info.dirty else '', python, auth)
    if has_incremental_gc(tuple(sys.version_info[:3]), sys.implementation.name):
        logger.warning('[RUNTIME] python %s carries the incremental garbage collector that 3.14.5 '
                       'reverted: cyclic garbage piles up in a long-running process (2026-09-30: '
                       '7 GB and 18-minute freezes). Upgrade the interpreter to 3.14.5 or later.',
                       info.python_version)
    return info
