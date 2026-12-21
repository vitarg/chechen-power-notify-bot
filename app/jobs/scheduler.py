from __future__ import annotations

import logging
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.services.container import AppContainer
from app.services.schedule import source_sync_trigger
from app.services.sync import SyncService

logger = logging.getLogger(__name__)


def create_scheduler(container: AppContainer) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=container.settings.timezone)
    sync_service = SyncService(
        settings=container.settings,
        session_factory=container.session_factory,
        bot=container.bot,
        log_hub=container.log_hub,
    )

    async def daytime_poll():
        now = datetime.now(container.settings.tz)
        result = await sync_service.sync(origin="scheduled")
        if not result.error and (now.hour, now.minute) == (8, 0):
            await sync_service.send_today_reminders()

    scheduler.add_job(
        daytime_poll,
        source_sync_trigger(container.settings.timezone),
        id="source_sync",
        replace_existing=True,
        misfire_grace_time=90,
        max_instances=2,
    )
    scheduler.add_job(
        sync_service.sync, "date", kwargs={"origin": "startup"}, id="startup_sync", misfire_grace_time=90
    )
    scheduler.add_job(
        _record_metrics,
        CronTrigger(minute=5, timezone=container.settings.timezone),
        args=[container],
        id="metrics_snapshot",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        _cleanup,
        CronTrigger(hour=3, minute=15, timezone=container.settings.timezone),
        args=[container],
        id="cleanup",
        replace_existing=True,
        max_instances=1,
    )
    return scheduler


async def _record_metrics(container: AppContainer) -> None:
    from app.admin.service import record_metrics_snapshot

    try:
        async with container.session_factory() as session:
            await record_metrics_snapshot(session, bot=container.bot, settings=container.settings)
    except Exception:
        logger.warning("Failed to record hourly metrics snapshot", exc_info=True)


async def _cleanup(container: AppContainer) -> None:
    from app.db import repositories as repo

    async with container.session_factory() as session:
        await repo.cleanup_old_data(session, older_than_days=90)
        await session.commit()
    logger.info("Old data cleanup completed")

