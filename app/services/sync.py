from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiohttp import ClientError
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.admin.logging_hub import AdminLogHub
from app.config import Settings
from app.db import repositories as repo
from app.db.models import OutageSegment, User, UserAddress, UserZoneSubscription
from app.domain import NotificationType, ParsedOutageSegment
from app.miniapp.snapshot import build_map_snapshot
from app.services.messages import NOTIFICATION_LABELS, format_segment_message
from app.services.notification_prefs import is_silent_delivery, should_skip_notification
from app.sources.chechenenergo import ChechenenergoClient
from app.subscriptions.zones import segment_subscription_match

logger = logging.getLogger(__name__)

# Планировщик, бот и веб-обработчики создают разные SyncService в одном event loop.
_sync_lock = asyncio.Lock()


@dataclass(frozen=True)
class SyncResult:
    events_found: int
    segments_found: int
    notifications_sent: int
    dry_run: bool = False
    error: str | None = None


@dataclass
class _DeliveryStats:
    sent: int = 0
    failed: int = 0


class SyncService:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        bot: Bot,
        log_hub: AdminLogHub | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.bot = bot
        self.log_hub = log_hub
        self.source = ChechenenergoClient(settings.source_api_url)

    async def sync(self, *, dry_run: bool = False) -> SyncResult:
        async with _sync_lock:
            return await self._sync(dry_run=dry_run)

    async def _sync(self, *, dry_run: bool) -> SyncResult:
        today = datetime.now(self.settings.tz).date()
        start_date = today - timedelta(days=1)
        end_date = today + timedelta(days=self.settings.lookahead_days)
        try:
            events = await self.source.fetch_events(start_date, end_date)
            checked_at = datetime.now(self.settings.tz)
        except Exception as exc:
            logger.exception("Source sync failed")
            async with self.session_factory() as session:
                check = await repo.record_source_error(session, str(exc))
                await session.commit()
            if check.consecutive_errors >= self.settings.error_alert_threshold:
                await self._notify_admins_about_source_error(str(exc), check.consecutive_errors)
            if self.log_hub is not None:
                await self.log_hub.record_event(
                    "ERROR",
                    "sync",
                    f"Ошибка синхронизации с источником (подряд: {check.consecutive_errors}): {exc}",
                    notify_telegram=False,
                )
            return SyncResult(0, 0, 0, dry_run=dry_run, error=str(exc))

        if dry_run:
            async with self.session_factory() as session:
                notifications = 0
                for event in events:
                    for segment in event.segments:
                        matches = await self._find_matches_for_parsed_segment(session, segment)
                        notifications += len(matches)
            return SyncResult(
                events_found=len(events),
                segments_found=sum(len(event.segments) for event in events),
                notifications_sent=notifications,
                dry_run=True,
            )

        stats = _DeliveryStats()
        async with self.session_factory() as session:
            processed: set[tuple[int, int]] = set()
            for event in sorted(events, key=lambda item: item.external_id):
                outage, changed_segments, created = await repo.upsert_outage_event(session, event)
                notification_type = NotificationType.INITIAL if created else NotificationType.UPDATE
                for segment in changed_segments:
                    processed.add((segment.id, segment.version))
                    await self._send_segment_notifications(session, segment, notification_type, stats)
                if created:
                    continue
                incoming = {item.segment_hash for item in event.segments}
                for segment in outage.segments:
                    key = (segment.id, segment.version)
                    if key in processed or segment.status != "active" or segment.event_date < today:
                        continue
                    if segment.segment_hash not in incoming:
                        continue
                    processed.add(key)
                    kind = NotificationType.INITIAL if segment.version == 1 else NotificationType.UPDATE
                    await self._send_segment_notifications(session, segment, kind, stats, retry=True)
            await repo.record_source_success(
                session, checked_at=checked_at, map_snapshot=build_map_snapshot(events, start_date, end_date)
            )
            await session.commit()

        result = SyncResult(
            events_found=len(events),
            segments_found=sum(len(event.segments) for event in events),
            notifications_sent=stats.sent,
        )
        if self.log_hub is not None:
            msg = (
                f"Синхронизация завершена: объявлений {result.events_found}, "
                f"участков {result.segments_found}, уведомлений {result.notifications_sent}."
            )
            await self.log_hub.record_event(
                "INFO",
                "sync",
                msg,
                details={
                    "events": result.events_found,
                    "segments": result.segments_found,
                    "notifications": result.notifications_sent,
                },
                notify_telegram=result.notifications_sent > 0,
            )
        await self._log_delivery_failures("Синхронизация", stats.failed)
        return result

    async def send_today_reminders(self) -> int:
        today = datetime.now(self.settings.tz).date()
        stats = _DeliveryStats()
        async with self.session_factory() as session:
            segments = await repo.active_segments_for_date(session, today)
            for segment in segments:
                await self._send_segment_notifications(session, segment, NotificationType.REMINDER, stats)
            await session.commit()
        await self._log_delivery_failures("Напоминания", stats.failed)
        return stats.sent

    async def _log_delivery_failures(self, operation: str, failed: int) -> None:
        if failed and self.log_hub is not None:
            await self.log_hub.record_event(
                "WARNING",
                "sync",
                f"{operation}. Не доставлено уведомлений: {failed}.",
                details={"failed": failed},
                notify_telegram=False,
            )

    async def notify_known_segments_for_user(self, telegram_id: int) -> int:
        async with _sync_lock:
            return await self._notify_known_segments_for_user(telegram_id)

    async def _notify_known_segments_for_user(self, telegram_id: int) -> int:
        today = datetime.now(self.settings.tz).date()
        sent = 0
        async with self.session_factory() as session:
            user = await repo.get_user_by_telegram_id(session, telegram_id)
            if user is None:
                return 0
            segments = await repo.future_segments(session, today, user_id=user.id)
            for segment in segments:
                zone_matches = await repo.find_matching_zone_subscriptions(session, segment, user_id=user.id)
                zones = zone_matches.get(user, [])
                if zones:
                    delivered = await self._deliver_to_user(
                        session,
                        user,
                        segment,
                        [],
                        zones,
                        NotificationType.BACKFILL,
                    )
                    if delivered or not user.is_active:
                        await session.commit()
                        sent += delivered
        return sent

    async def _send_segment_notifications(
        self,
        session: AsyncSession,
        segment: OutageSegment,
        notification_type: NotificationType,
        stats: _DeliveryStats,
        *,
        retry: bool = False,
    ) -> None:
        matches = await self._find_notification_targets(session, segment)
        if not matches:
            return
        if retry:
            notified = await repo.notified_user_ids(session, segment)
            # Уточнение мест парсером может сбросить updated_at в ORM после flush.
            if segment.version > 1 and "updated_at" in inspect(segment).expired_attributes:
                await session.refresh(segment, ["updated_at"])
            announced_at = segment.created_at if segment.version == 1 else segment.updated_at
        for user, (addresses, zones) in matches.items():
            if retry:
                if not user.is_active or user.id in notified:
                    continue
                addresses = [address for address in addresses if address.created_at <= announced_at]
                zones = [zone for zone in zones if zone.created_at <= announced_at]
                if not addresses and not zones:
                    continue
            stats.sent += await self._deliver_to_user(
                session, user, segment, addresses, zones, notification_type, stats
            )

    async def _deliver_to_user(
        self,
        session: AsyncSession,
        user: User,
        segment: OutageSegment,
        addresses: list[UserAddress],
        zones: list[UserZoneSubscription],
        notification_type: NotificationType,
        stats: _DeliveryStats | None = None,
    ) -> int:
        if should_skip_notification(user, notification_type):
            return 0
        titles = [address.title for address in addresses]
        match = segment_subscription_match(repo._segment_to_domain(segment))
        zone_names = [
            f"{subscription.display_name} ({reason})"
            if (reason := match.reason_for(subscription.normalized_name))
            else subscription.display_name
            for subscription in zones
        ]
        notification = await repo.create_notification(
            session,
            user_id=user.id,
            segment_id=segment.id,
            notification_type=notification_type,
            segment_version=segment.version,
            address_titles=titles,
            zone_names=zone_names,
        )
        if notification is None:
            return 0
        kind = NOTIFICATION_LABELS[notification_type]
        now = datetime.now(self.settings.tz)
        silent = is_silent_delivery(user, segment, notification_type, now)
        send_kwargs = {"disable_notification": True} if silent else {}
        text = format_segment_message(segment, titles, zone_names, kind=kind)
        try:
            try:
                await self.bot.send_message(user.telegram_id, text, **send_kwargs)
            except TelegramRetryAfter as exc:
                if exc.retry_after > 30:
                    raise
                await asyncio.sleep(exc.retry_after)
                await self.bot.send_message(user.telegram_id, text, **send_kwargs)
        except TelegramForbiddenError:
            user.is_active = False
            logger.info("User telegram_id=%s blocked the bot; marked inactive", user.telegram_id)
        except (TelegramAPIError, ClientError, OSError) as exc:
            logger.warning("Delivery failed for telegram_id=%s: %s", user.telegram_id, type(exc).__name__)
            # Освобождаем уникальный ключ для следующей попытки доставки.
            await session.delete(notification)
            await session.flush()
        else:
            return 1
        if stats is not None:
            stats.failed += 1
        return 0

    async def _find_notification_targets(
        self,
        session: AsyncSession,
        segment: OutageSegment,
    ) -> dict[User, tuple[list[UserAddress], list[UserZoneSubscription]]]:
        """Собирает явные подписки и, только по feature flag, старый матчинг адресов."""
        zone_matches = await repo.find_matching_zone_subscriptions(session, segment)
        targets: dict[User, tuple[list[UserAddress], list[UserZoneSubscription]]] = {
            user: ([], zones) for user, zones in zone_matches.items()
        }
        if not self.settings.legacy_address_matching_enabled:
            return targets
        for user, addresses in (await repo.find_matching_addresses(session, segment)).items():
            current_addresses, current_zones = targets.get(user, ([], []))
            targets[user] = (current_addresses + addresses, current_zones)
        return targets

    async def _find_matches_for_parsed_segment(
        self,
        session: AsyncSession,
        segment: ParsedOutageSegment,
    ) -> dict[int, list[str]]:
        matches_by_user: dict[int, list[str]] = defaultdict(list)
        zone_matches = await repo.find_matching_zone_subscriptions(session, segment)
        for user, zones in zone_matches.items():
            matches_by_user[user.telegram_id].extend(f"Зона: {zone.display_name}" for zone in zones)
        if self.settings.legacy_address_matching_enabled:
            matches = await repo.find_matching_addresses(session, segment)
            for user, addresses in matches.items():
                matches_by_user[user.telegram_id].extend(address.title for address in addresses)
        return matches_by_user

    async def _notify_admins_about_source_error(self, error: str, consecutive_errors: int) -> None:
        text = (
            "Проблема с источником\n\n"
            "Сайт Чеченэнерго недоступен или изменилась структура страницы.\n"
            f"Ошибок подряд: {consecutive_errors}\n"
            f"Ошибка: {error[:1000]}"
        )
        for admin_id in self.settings.admin_ids:
            await self.bot.send_message(admin_id, text)
