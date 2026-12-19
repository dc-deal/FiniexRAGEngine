"""`GET /v1/briefings/{briefing_id}/issues` and `…/issues/{name}` — the kept issues of a briefing, read remotely.

Every run keeps its rendered issue and the selection it was written from under
`<output_dir>/<briefing_id>/` (`briefing_job.py`): why each story is in it, the week-ahead items with their
follow-ups, each image's subject. Reading them used to mean a file copy from the server; this is the remote path
— the operator's standing rule that what runs on the server can be maintained from outside.

Behind `briefings:<briefing_id>`: an issue carries newsletter content and the deployment's choice of sources. The
listing names only files of the issue pattern (`issue_YYYY-MM-DD_HHMM.html|json`), and a file is served only when
the listing has it — no path is built from the request.
"""
import re
from datetime import date
from pathlib import Path
from typing import Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Security
from fastapi.responses import FileResponse

from finiexragengine.types.api_types import BriefingIssueEntry, BriefingIssueList

_ISSUE = re.compile(r'^issue_(\d{4}-\d{2}-\d{2})_(\d{4})\.(html|json)$')
_MEDIA = {'html': 'text/html; charset=utf-8', 'json': 'application/json'}


def build_briefing_router(directories: Dict[str, Path],
                          grant: Optional[Callable[..., None]] = None) -> APIRouter:
    """`directories` maps each configured briefing to the directory its runs keep their issues in."""
    guards = [Security(grant, scopes=['briefings'])] if grant is not None else []
    router = APIRouter(prefix='/v1/briefings', tags=['briefings'], dependencies=guards)

    def kept(briefing_id: str) -> Dict[str, Path]:
        directory = directories.get(briefing_id)
        if directory is None:
            raise HTTPException(status_code=404, detail=f'no briefing named {briefing_id!r}')
        if not directory.is_dir():
            return {}
        return {path.name: path for path in directory.iterdir() if _ISSUE.match(path.name) and path.is_file()}

    @router.get('/{briefing_id}/issues', response_model=BriefingIssueList)
    def issues(briefing_id: str,
               since: Optional[date] = Query(None, alias='from', description='first issue date (inclusive)'),
               until: Optional[date] = Query(None, alias='to', description='last issue date (inclusive)')
               ) -> BriefingIssueList:
        """The kept issues, newest first: each issue's page and its selection, by issue date and hour."""
        entries: List[BriefingIssueEntry] = []
        for name, path in kept(briefing_id).items():
            day, hour, kind = _ISSUE.match(name).groups()
            issued = date.fromisoformat(day)
            if (since is not None and issued < since) or (until is not None and issued > until):
                continue
            entries.append(BriefingIssueEntry(name=name, issue_date=day, slot=f'{hour[:2]}:{hour[2:]}', kind=kind,
                                              bytes=path.stat().st_size))
        entries.sort(key=lambda entry: (entry.issue_date, entry.slot, entry.kind), reverse=True)
        return BriefingIssueList(briefing_id=briefing_id, issues=entries)

    @router.get('/{briefing_id}/issues/{name}')
    def issue(briefing_id: str, name: str) -> FileResponse:
        """One kept file: the rendered page (`.html`, images inlined) or the selection (`.json`)."""
        path = kept(briefing_id).get(name)
        if path is None:
            raise HTTPException(status_code=404, detail=f'briefing {briefing_id!r} keeps no issue file {name!r}')
        return FileResponse(path, media_type=_MEDIA[_ISSUE.match(name).group(3)])

    return router
