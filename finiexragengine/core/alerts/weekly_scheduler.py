"""Weekly report cron (ISSUE_27) — the one APScheduler owner in the process.

Wraps an `AsyncIOScheduler` with `CronTrigger` jobs built from validated config fields, mapped 1:1 — no
raw cron strings. Runs inside the API process lifespan next to the worker supervisor; every job is fully
caught: a failed build/send is a lost message and a log line, never a dead scheduler or app.

The jobs: the weekly report and the price probe (both with Telegram), and one job per enabled briefing
(e-mail, independent of Telegram). Each half is optional, so an engine without Telegram still schedules its
briefings, and one without briefings keeps exactly the scheduler it had.
"""
import logging
from datetime import datetime
from typing import Awaitable, Callable, Optional, Sequence, Tuple

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from finiexragengine.types.config_types.app_config_types import (
    PricingProbeConfig,
    WeeklyReportConfig,
)
from finiexragengine.types.config_types.briefing_types import BriefingConfig

logger = logging.getLogger(__name__)

# The scheduler calls back into "build + render + send" — it owns timing, nothing else.
SendCallback = Callable[[], Awaitable[None]]


class WeeklyScheduler:

    def __init__(self, config: Optional[WeeklyReportConfig] = None,
                 send_weekly: Optional[SendCallback] = None,
                 probe_config: Optional[PricingProbeConfig] = None,
                 run_probe: Optional[SendCallback] = None,
                 briefings: Sequence[Tuple[BriefingConfig, SendCallback]] = ()) -> None:
        self._config = config
        self._send_weekly = send_weekly
        self._briefings = list(briefings)
        # The price-drift guard (ISSUE_67) rides here rather than bringing a second scheduler: this
        # unit is the one APScheduler owner in the process, and its own note always said further
        # jobs belong in it. Both halves are optional — an engine without the probe configured keeps
        # exactly the scheduler it had.
        self._probe_config = probe_config
        self._run_probe = run_probe
        self._scheduler: Optional[AsyncIOScheduler] = None

    @property
    def has_weekly(self) -> bool:
        return self._config is not None and self._send_weekly is not None

    def start(self) -> None:
        """Schedule the jobs — must run on a live asyncio loop (API lifespan)."""
        self._scheduler = AsyncIOScheduler(timezone=self._config.timezone if self._config else 'UTC')
        if self.has_weekly:
            self._scheduler.add_job(
                self._run, self.trigger(), id='weekly_report',
                coalesce=True, misfire_grace_time=3600)
        self._scheduler.start()
        if self.has_weekly:
            logger.info('weekly report scheduled — next run %s', self.next_run)
        # A briefing's own time zone travels with its trigger: an issue at 06:00 stays at 06:00 across
        # daylight saving, whatever the scheduler's default zone.
        for briefing, send in self._briefings:
            job_id = f'briefing_{briefing.briefing_id}'
            self._scheduler.add_job(
                self._run_briefing, self.briefing_trigger(briefing), args=[briefing.briefing_id, send],
                id=job_id, coalesce=True, misfire_grace_time=3600)
            logger.info('briefing %s scheduled — next issue %s', briefing.briefing_id,
                        self.next_run_of(job_id))
        if self._probe_config is not None and self._run_probe is not None:
            self._scheduler.add_job(
                self._run_probe_job, self.probe_trigger(), id='price_probe',
                coalesce=True, misfire_grace_time=3600)
            logger.info('price probe scheduled — next run %s', self.next_run_of('price_probe'))

    def stop(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None

    def trigger(self) -> CronTrigger:
        """The config→CronTrigger mapping (own seam so the parse is testable)."""
        return CronTrigger(day_of_week=self._config.day_of_week,
                           hour=self._config.hour, minute=self._config.minute,
                           timezone=self._config.timezone)

    @staticmethod
    def briefing_trigger(briefing: BriefingConfig) -> CronTrigger:
        """A briefing's days, hour and minute in its own time zone."""
        return CronTrigger(day_of_week=','.join(briefing.weekdays), hour=briefing.hour,
                           minute=briefing.minute, timezone=briefing.timezone)

    def probe_trigger(self) -> CronTrigger:
        """The probe's own cron mapping — deliberately its own fields, not the report's.

        It runs BEFORE the weekly report by default, so a drift is already in hand when the report
        is read rather than arriving after it.
        """
        config = self._probe_config
        return CronTrigger(day_of_week=config.day_of_week, hour=config.hour,
                           minute=config.minute, timezone=config.timezone)

    def next_run_of(self, job_id: str) -> Optional[datetime]:
        if self._scheduler is None:
            return None
        job = self._scheduler.get_job(job_id)
        return job.next_run_time if job else None

    @property
    def next_run(self) -> Optional[datetime]:
        return self.next_run_of('weekly_report')

    async def _run(self) -> None:
        # Never propagate: the report is best-effort, the scheduler must survive it.
        try:
            await self._send_weekly()
        except Exception:
            logger.exception('weekly report job failed')

    async def _run_briefing(self, briefing_id: str, send: SendCallback) -> None:
        # The same rule: a briefing makes a paid call, reads the journal and talks SMTP — a failure costs one
        # issue and a log line, never the scheduler the weekly report shares.
        try:
            await send()
        except Exception:
            logger.exception('briefing %s job failed', briefing_id)

    async def _run_probe_job(self) -> None:
        # Same rule, and it matters more here: the probe makes a paid call and touches the network,
        # so it has more ways to fail — and a failure must cost one log line, never the weekly
        # report that shares this scheduler.
        try:
            await self._run_probe()
        except Exception:
            logger.exception('price probe job failed')
