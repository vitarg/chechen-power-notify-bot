from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.services.container import AppContainer
from app.services.sync import SyncService

logger = logging.getLogger(__name__)


def source_sync_trigger(timezone: str) -> CronTrigger:
    return CronTrigger(day_of_week="mon-fri", hour="10-18", minute=0, timezone=timezone)


def create_scheduler(container: AppContainer) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=container.settings.timezone)
    sync_service = SyncService(
        settings=container.settings,
        session_factory=container.session_factory,
        bot=container.bot,
        log_hub=container.log_hub,
    )
    scheduler.add_job(
        sync_service.sync,
        source_sync_trigger(container.settings.timezone),
        kwargs={"dry_run": False},
        id="source_sync",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        sync_service.send_today_reminders,
        CronTrigger(hour=8, minute=0, timezone=container.settings.timezone),
        id="daily_reminders",
        replace_existing=True,
        max_instances=1,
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

