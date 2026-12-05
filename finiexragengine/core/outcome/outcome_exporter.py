"""Export persisted outcomes to the rotated JSONL archive (ISSUE_13 — handover path).

The durable live archive is the collector's job (ISSUE_9); this is the *manual* handover /
backfill path that reads the engine's own immutable journal (`outcomes`) and writes the
**same** bucketed layout (`<stream>/<bucket>.jsonl`) — so a day of real signals can be
handed to a consumer (the Testing IDE, #141) without the collector running yet.

Two properties make it redundancy-proof, which is the whole point:

- **Closed buckets only.** A line lands in the bucket of its `collected_msc`; the current
  (still-growing) bucket is skipped unless explicitly asked for (`include_open`). A day
  handed over is therefore frozen — never re-emitted with different content.
- **Idempotent full rewrite.** Each bucket file is rewritten in full from the journal,
  ordered by (ts, id); a closed day never gains rows, so re-running yields a byte-identical
  file. No append, no dedup bookkeeping — the journal is the single source.

`collected_msc` here is the envelope's analysis `timestamp` in epoch-ms: there is no
collector receive-time in a DB export, and this matches the mock the IDE validated against.
Every line declares `collected_msc_timebase: 'utc'` as a constant of the code (ISSUE_9) — a
consumer must never have to *infer* which time base an arrival stamp is in, which is the defect
the cross-collector contract was written after. No `anchor_*` clamp counters ride here: this path
derives `collected_msc` from the envelope instead of sampling a clock, so a clamp would be
vacuous. The engine's real clock lives on `available_msc`, inside the envelope, with its own
`available_msc_*` counters.
"""
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import psycopg

from finiexragengine.exceptions.ragengine_errors import VectorStoreError
from finiexragengine.types.config_types.app_config_types import WeeklyReportConfig
from finiexragengine.utils.archive_layout import Boundary, bucket_closes_at, bucket_name, bucket_span


@dataclass
class ExportedFile:
    """One written bucket file — the handover unit."""
    path: Path
    stream_id: str
    bucket: str
    lines: int


@dataclass
class ExportResult:
    """What the export produced — a typed result, not a bare list (stage-boundary rule)."""
    files: List[ExportedFile] = field(default_factory=list)
    skipped_open: List[str] = field(default_factory=list)      # bucket names still growing
    # When the still-growing bucket stops growing, in UTC. Carried so the CLI can say *when* rather
    # than only *that* — see `bucket_closes_at`. None when nothing was skipped.
    open_closes_at: Optional[datetime] = None
    skipped_flagged: List[str] = field(default_factory=list)   # 'stream/bucket' already exported
    total_lines: int = 0


@dataclass
class ArchiveSlice:
    """One stream's archive lines inside a bounded window — what the archive route serves.

    `exceeded` means the window holds more lines than the caller's cap. The route then refuses the
    whole window rather than serving part of it, so `lines` stays empty in that case.
    """
    lines: List[Dict[str, Any]] = field(default_factory=list)
    exceeded: bool = False


@dataclass
class ArchiveDay:
    """One UTC day of a stream's archive: how many lines, and whether the daily handover took it."""
    day: str
    lines: int
    exported: bool


class OutcomeArchiveExporter:
    """Reads `outcomes` and writes the rotated JSONL archive layout. Pure read + file write."""

    def __init__(self, database_url: str, table: str = 'outcomes') -> None:
        self._database_url = database_url
        self._table = table

    def export(self, out_dir: Path, *, boundary: Boundary = 'daily',
               pipeline: Optional[str] = None, day: Optional[str] = None,
               since: Optional[str] = None, incremental: bool = False,
               include_open: bool = False,
               now: Optional[datetime] = None) -> ExportResult:
        """Write one JSONL file per (stream, closed bucket) under `out_dir`.

        The scope selectors narrow *which* closed buckets are written; every written closed
        bucket is then flagged in `archive_export_log` (the "already handed over" record).

        Args:
            out_dir: archive root; files land at `<out_dir>/<stream_id>/<bucket>.jsonl`.
            boundary: 'daily' | 'weekly' bucket size.
            pipeline: restrict to one stream id (default: every stream in the store).
            day: restrict to the bucket a given `YYYY-MM-DD` falls into.
            since: lower bound — only buckets on/after the one `YYYY-MM-DD` falls into (whole
                buckets, so a mid-day cut can never split one).
            incremental: skip closed buckets already flagged in `archive_export_log` (only the
                not-yet-exported ones). The other selectors ignore the flag but still set it.
            include_open: also write the current, still-growing bucket — a throwaway peek, NOT
                redundancy-safe and never flagged (a later run rewrites the then-closed day).
            now: reference time for the closed-bucket cut (default: wall-clock UTC).
        """
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        current = bucket_name(now, boundary)
        target = bucket_name(_parse_day(day), boundary) if day else None
        since_bucket = bucket_name(_parse_day(since), boundary) if since else None

        # The index first — which (stream, bucket) pairs hold rows — from an aggregate that never
        # touches the envelope column. Selection happens on the index, and only a selected bucket's
        # rows are ever read: the journal is never loaded whole, in any mode (it once was, on
        # every weekly run, for a handful of new days — the Saturday memory step).
        index = self._bucket_index(boundary, pipeline)       # {(stream, bucket): bucket start}
        # Incremental consults the flag; every other mode ignores it for *selection* (but still
        # writes it below), so a re-export of an already-handed-over day stays possible on demand.
        flagged = self._flagged_buckets(boundary) if incremental else set()

        result = ExportResult()
        written_flags: List[Tuple[str, str, int]] = []       # (stream, bucket, lines) to flag
        for (stream, bucket), bucket_start in sorted(index.items()):
            if target is not None and bucket != target:
                continue
            if since_bucket is not None and bucket < since_bucket:
                continue
            # A bucket is closed once the clock has moved past it (sortable names ⇒ a plain
            # comparison is chronological). The open one is skipped unless asked for.
            is_open = bucket >= current
            if is_open and not include_open:
                if bucket not in result.skipped_open:
                    result.skipped_open.append(bucket)
                continue
            if incremental and not is_open and (stream, bucket) in flagged:
                result.skipped_flagged.append(f'{stream}/{bucket}')
                continue
            # One bucket in memory at a time: read, write, let go.
            start, end = bucket_span(bucket_start, boundary)
            lines = self.read_window(stream, start, end)
            path = out_dir / stream / f'{bucket}.jsonl'
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(path, archive_text(lines))
            result.files.append(ExportedFile(path, stream, bucket, len(lines)))
            result.total_lines += len(lines)
            # A finished (closed) handover is flagged; an --include-open peek is not — the day
            # still grows, and its real, frozen export comes once it closes.
            if not is_open:
                written_flags.append((stream, bucket, len(lines)))

        if written_flags:
            self._flag_exported(boundary, written_flags)
        result.skipped_open.sort()
        if result.skipped_open:
            result.open_closes_at = bucket_closes_at(now, boundary)
        result.skipped_flagged.sort()
        return result

    def _bucket_index(self, boundary: Boundary, pipeline: Optional[str],
                      ) -> Dict[Tuple[str, str], datetime]:
        """Every (stream, bucket) that holds rows, with the bucket's first UTC day — counts only.

        The aggregate groups by UTC day in SQL and folds days into buckets here, through
        `bucket_name`: one definition of a bucket, never a second one written in SQL date formats.
        """
        where, params = ('', [])
        if pipeline is not None:
            where, params = ('WHERE pipeline_id = %s', [pipeline])
        try:
            with psycopg.connect(self._database_url) as conn, conn.cursor() as cur:
                # No table yet = nothing produced; an empty export, not a crash.
                if not _table_exists(cur, self._table):
                    return {}
                cur.execute(
                    f"SELECT DISTINCT pipeline_id, to_char(ts AT TIME ZONE 'UTC', 'YYYY-MM-DD') "
                    f'FROM {self._table} {where}', params)
                days = cur.fetchall()
        except psycopg.Error as exc:
            raise VectorStoreError(f'outcome export failed: {exc}') from exc
        index: Dict[Tuple[str, str], datetime] = {}
        for stream, day in days:
            moment = _parse_day(day)
            key = (stream, bucket_name(moment, boundary))
            index[key] = min(index.get(key, moment), moment)
        return index

    def read_window(self, pipeline: str, start: datetime, end: datetime) -> List[Dict[str, Any]]:
        """One stream's archive lines with `start <= ts < end`, oldest first — the bucket read.

        The one read every whole-bucket consumer shares: the file export and the package builder.
        Ordered (ts, id) and shaped by `_archive_line`, so a day read here, rendered with
        `archive_text`, is byte for byte the exported file of that day.
        """
        try:
            with psycopg.connect(self._database_url) as conn, conn.cursor() as cur:
                if not _table_exists(cur, self._table):
                    return []
                cur.execute(
                    f'SELECT ts, envelope FROM {self._table} '
                    'WHERE pipeline_id = %s AND ts >= %s AND ts < %s ORDER BY ts, id',
                    (pipeline, start, end))
                rows = cur.fetchall()
        except psycopg.Error as exc:
            raise VectorStoreError(f'outcome export failed: {exc}') from exc
        return [_archive_line(ts, envelope) for ts, envelope in rows]

    def lines_between(self, pipeline: str, start: datetime, end: datetime,
                      max_lines: int) -> ArchiveSlice:
        """One stream's archive lines with `start <= ts < end`, oldest first — read-only.

        The archive route's read, deliberately not `export()`: it writes no file and never touches
        `archive_export_log`, so pulling a window over HTTP cannot mark a day as handed over — the
        incremental export keeps deciding from its own record. Ordered like the file export
        (ts, id) and built by the same `_archive_line`, so a full UTC day read here equals that
        day's exported file line for line.

        Reads at most `max_lines + 1` rows: one more than the cap is enough to know the window is
        too large, and a table that grows for years is never read unbounded.
        """
        try:
            with psycopg.connect(self._database_url) as conn, conn.cursor() as cur:
                if not _table_exists(cur, self._table):
                    return ArchiveSlice()
                cur.execute(
                    f'SELECT ts, envelope FROM {self._table} '
                    'WHERE pipeline_id = %s AND ts >= %s AND ts < %s ORDER BY ts, id LIMIT %s',
                    (pipeline, start, end, max_lines + 1))
                rows = cur.fetchall()
        except psycopg.Error as exc:
            raise VectorStoreError(f'archive window read failed: {exc}') from exc
        if len(rows) > max_lines:
            return ArchiveSlice(exceeded=True)
        return ArchiveSlice(lines=[_archive_line(ts, envelope) for ts, envelope in rows])

    def day_counts(self, pipeline: str) -> List[ArchiveDay]:
        """Lines per UTC day for one stream, oldest first, with the daily handover flag — read-only.

        `exported` is READ from `archive_export_log` (daily boundary), so a caller can see which
        days the incremental export has already handed over; this never changes that record.
        """
        try:
            with psycopg.connect(self._database_url) as conn, conn.cursor() as cur:
                if not _table_exists(cur, self._table):
                    return []
                # The UTC calendar day — the same bucket `bucket_name(ts, 'daily')` names.
                cur.execute(
                    f"SELECT to_char(ts AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day, count(*) "
                    f'FROM {self._table} WHERE pipeline_id = %s GROUP BY day ORDER BY day',
                    (pipeline,))
                counts = cur.fetchall()
                exported: Set[str] = set()
                if _table_exists(cur, 'archive_export_log'):
                    cur.execute('SELECT bucket FROM archive_export_log '
                                'WHERE stream_id = %s AND boundary = %s', (pipeline, 'daily'))
                    exported = {row[0] for row in cur.fetchall()}
        except psycopg.Error as exc:
            raise VectorStoreError(f'archive day index read failed: {exc}') from exc
        return [ArchiveDay(day=day, lines=lines, exported=day in exported)
                for day, lines in counts]

    def _flagged_buckets(self, boundary: Boundary) -> Set[Tuple[str, str]]:
        """The (stream, bucket) pairs already exported for this boundary — the incremental skip
        set. A missing table (fresh DB, migration pending) means nothing is flagged yet."""
        try:
            with psycopg.connect(self._database_url) as conn, conn.cursor() as cur:
                cur.execute('SELECT count(*) FROM information_schema.tables '
                            'WHERE table_name = %s', ('archive_export_log',))
                if cur.fetchone()[0] == 0:
                    return set()
                cur.execute('SELECT stream_id, bucket FROM archive_export_log '
                            'WHERE boundary = %s', (boundary,))
                return {(row[0], row[1]) for row in cur.fetchall()}
        except psycopg.Error as exc:
            raise VectorStoreError(f'reading archive export log failed: {exc}') from exc

    def _flag_exported(self, boundary: Boundary,
                       written: List[Tuple[str, str, int]]) -> None:
        """Mark each written closed bucket as handed over (upsert — a re-export refreshes it)."""
        try:
            with psycopg.connect(self._database_url) as conn, conn.cursor() as cur:
                cur.executemany(
                    'INSERT INTO archive_export_log (stream_id, bucket, boundary, lines) '
                    'VALUES (%s, %s, %s, %s) '
                    'ON CONFLICT (stream_id, bucket, boundary) '
                    'DO UPDATE SET exported_at = now(), lines = EXCLUDED.lines',
                    [(stream, bucket, boundary, lines) for stream, bucket, lines in written])
        except psycopg.Error as exc:
            raise VectorStoreError(f'writing archive export log failed: {exc}') from exc


def _archive_line(ts: datetime, envelope: Any) -> Dict[str, Any]:
    """One archive line — THE line shape, shared by the file export and the archive route.

    collected_msc = analysis time in epoch-ms (no collector receive-time exists for a DB export;
    consistent with the validated mock), plus the time-base declaration. Prepended so the line is
    exactly `{collected_msc, timebase, ...envelope}` — the shape #9/#141 expect. On this path
    `collected_msc` equals `available_msc` to within the persistence call, which is itself the
    honest statement that no independent arrival clock exists here.
    """
    env = envelope if isinstance(envelope, dict) else json.loads(envelope)
    ts = ts.astimezone(timezone.utc)
    return {'collected_msc': int(ts.timestamp() * 1000), 'collected_msc_timebase': 'utc', **env}


def archive_text(lines: List[Dict[str, Any]]) -> str:
    """A bucket file's whole text: one JSON line per archive line, each ending in a newline.

    THE file rendering — the export writes it, the package builder zips its UTF-8 bytes — so a
    package member and the exported file of the same day cannot drift apart.
    """
    return ''.join(json.dumps(line) + '\n' for line in lines)


def _table_exists(cur: psycopg.Cursor, table: str) -> bool:
    """A missing table (fresh DB, migration pending) means nothing was produced — never a crash."""
    cur.execute('SELECT count(*) FROM information_schema.tables WHERE table_name = %s', (table,))
    return cur.fetchone()[0] > 0


def _parse_day(day: str) -> datetime:
    parsed = datetime.fromisoformat(day)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _atomic_write(path: Path, text: str) -> None:
    """Write `text` to `path` atomically — a per-process temp file in the same directory, then
    `os.replace` (an atomic rename on one filesystem). Two exporters racing on the same closed
    bucket then resolve to last-writer-wins with a *whole* file, never a torn one — the guarantee
    the incremental export needs once a second scheduled writer exists (ISSUE_13)."""
    tmp = path.parent / f'.{path.name}.{os.getpid()}.tmp'
    # `newline='\n'`: text mode would write every line end as the platform's, `\r\n` on Windows, so the file
    # a package carries would differ byte for byte from the archive route's lines (found by the production
    # suite, 2026-12-05). A bucket is rewritten whole, so files written before take `\n` at their next write.
    tmp.write_text(text, encoding='utf-8', newline='\n')
    os.replace(tmp, path)


def auto_export_weekly(weekly_cfg: WeeklyReportConfig, database_url: str, *,
                       now: Optional[datetime] = None) -> Optional[ExportResult]:
    """Dump the closed-day archive alongside a weekly report, when enabled (ISSUE_13).

    The shared coupling for the CLI (`report_cli`) and the scheduled weekly (API lifespan). Runs
    **incrementally**: only days that have closed since the last export are read and written (the
    `archive_export_log` flag), so the weekly never rebuilds — nor loads — the whole history. Whole
    buckets only — byte-identical to a manual `export_cli` run. Returns None when the knob is off,
    so the caller can stay silent.
    """
    if not weekly_cfg.export_outcomes:
        return None
    # Incremental: the weekly run writes only the days that closed since the last export
    # (via the archive_export_log flag) — never a full-history rebuild.
    return OutcomeArchiveExporter(database_url).export(
        Path(weekly_cfg.export_dir), boundary='daily', incremental=True, now=now)
