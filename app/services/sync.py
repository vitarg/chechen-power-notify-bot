from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from random import uniform
from time import monotonic

import httpx
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiohttp import ClientError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.admin.logging_hub import AdminLogHub
from app.config import Settings
from app.db import repositories as repo
from app.db.models import OutageSegment, User, UserAddress, UserZoneSubscription
from app.domain import NotificationType
from app.miniapp.snapshot import build_map_snapshot
from app.services.messages import NOTIFICATION_LABELS, format_segment_message
from app.services.notification_prefs import is_silent_delivery, should_skip_notification
from app.services.publication import active_copies, publish_schedule
from app.services.schedule import fresh_snapshot, interval_bounds, next_poll, plan_key, unavailable
from app.sources.chechenenergo import ChechenenergoClient, fetch_detail_description, html_to_text
from app.subscriptions.zones import segment_subscription_match

logger = logging.getLogger(__name__)

# Планировщик, бот и веб-обработчики создают разные SyncService в одном event loop.
_sync_lock = asyncio.Lock()
_delivery_lock = asyncio.Lock()
_running: asyncio.Task | None = None
_next_attempt: dict = {}


@dataclass
class _PollSignals:
    failed: bool = False
    recovered: bool = False
    alerts: list[str] = field(default_factory=list)
    recheck: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class SyncResult:
    events_found: int
    segments_found: int
    notifications_sent: int
    dry_run: bool = False
    error: str | None = None
    metrics: dict = field(default_factory=dict, compare=False)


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

    async def sync(self, *, dry_run: bool = False, origin: str = "manual") -> SyncResult:
        global _running
        if dry_run:
            async with _sync_lock:
                return await self._poll(True, origin, _PollSignals())

        requested = datetime.now(self.settings.tz)
        while _running and not _running.done():
            started, result = await asyncio.shield(_running)
            if requested < next_poll(started, self.settings.tz):
                return result
        if origin == "scheduled" and monotonic() < _next_attempt.get(self.session_factory, 0):
            return SyncResult(0, 0, 0, error="Опрос отложен после ошибки источника")
        signals = _PollSignals()
        _running = asyncio.create_task(self._working_poll(origin, signals))
        _, result = await asyncio.shield(_running)
        await self._report_poll(signals, result)
        if result.error:
            return result
        stats = await self._send_confirmed()
        return replace(result, notifications_sent=stats.sent)

    async def _working_poll(self, origin, signals):
        async with _sync_lock:
            started = datetime.now(self.settings.tz)
            return started, await self._poll(False, origin, signals)

    async def _report_poll(self, signals: _PollSignals, result: SyncResult):
        if not self.log_hub:
            return
        if signals.failed and result.error:
            await self.log_hub.record_event("ERROR", "sync", f"Сбой опроса Чеченэнерго: {result.error[:300]}")
        if signals.recovered:
            await self.log_hub.record_event("INFO", "sync", "Опрос Чеченэнерго восстановлен.", notify_telegram=True)
        for external_id, url in signals.recheck:
            # Diagnostic only. The detail page cannot reinstate a missing calendar entry.
            try:
                async with asyncio.timeout(15), httpx.AsyncClient() as client:
                    text = html_to_text(await fetch_detail_description(client, url))
                status = "доступна" if text else "пустая"
            except (TimeoutError, httpx.HTTPError, ValueError, KeyError):
                status = "недоступна"
            signals.alerts.append(f"Страница №{external_id} {status}")
        if signals.alerts:
            await self.log_hub.record_event(
                "WARNING", "sync", "Рассылка приостановлена. " + ", ".join(signals.alerts), notify_telegram=True
            )

    async def _poll(self, dry_run: bool, origin: str, signals: _PollSignals) -> SyncResult:
        started = datetime.now(self.settings.tz)
        start = started.date() - timedelta(days=1)
        end = started.date() + timedelta(days=self.settings.lookahead_days)
        metrics = {"origin": origin, "from": str(start), "through": str(end)}
        before = monotonic()
        check_id = None
        try:
            events = await self.source.fetch_events(start, end)
            checked = datetime.now(self.settings.tz)
            metrics.update(self.source.metrics, response_at=checked.isoformat())
            snapshot = build_map_snapshot(events, start, end)
            count = sum(len(event.segments) for event in events)
            async with self.session_factory() as session:
                if dry_run:
                    metrics["snapshot_bytes"] = len(json.dumps(snapshot, ensure_ascii=False).encode())
                    metrics["elapsed_ms"] = round((monotonic() - before) * 1000)
                    return await self._preview(session, events, started, end, metrics)
                previous = await repo.last_source_check(session, source="chechenenergo")
                signals.alerts, signals.recheck = await publish_schedule(session, events, snapshot, started, previous)
                metrics["snapshot_bytes"] = len(json.dumps(snapshot, ensure_ascii=False).encode())
                metrics["elapsed_ms"] = round((monotonic() - before) * 1000)
                check = await repo.record_source_success(
                    session, started_at=started, checked_at=checked, map_snapshot=snapshot, poll_details=metrics
                )
                check_id = check.id
                await session.commit()
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            metrics.update(self.source.metrics, elapsed_ms=round((monotonic() - before) * 1000))
            if dry_run:
                return SyncResult(0, 0, 0, dry_run=True, error=error, metrics=metrics)
            try:
                async with self.session_factory() as session:
                    if check_id and await repo.latest_check_id(session) == check_id:
                        unavailable.discard(self.session_factory)
                        _next_attempt.pop(self.session_factory, None)
                        return SyncResult(len(events), count, 0, metrics=metrics)
                    failure = await repo.record_source_error(session, error, started_at=started, poll_details=metrics)
                    await session.commit()
                failures = failure.consecutive_errors
                delay = min(3600, 600 * 2 ** min(3, failures - 1)) - uniform(1, 30)
                _next_attempt[self.session_factory] = max(
                    before + delay, monotonic() + metrics.get("retry_after", 0)
                )
                signals.failed = failures == self.settings.error_alert_threshold
            except Exception:
                unavailable.add(self.session_factory)
                logger.warning("Cannot persist failed calendar check")
            signals.alerts.clear()
            signals.recheck.clear()
            return SyncResult(0, 0, 0, error=error, metrics=metrics)

        unavailable.discard(self.session_factory)
        _next_attempt.pop(self.session_factory, None)
        signals.recovered = bool(previous and previous.consecutive_errors >= self.settings.error_alert_threshold)
        return SyncResult(len(events), count, 0, metrics=metrics)

    async def _preview(self, session, events, started, end, metrics):
        start = started.date() - timedelta(days=1)
        saved = await repo.schedule_outages(session, start, end)
        copies = active_copies(saved)
        existing = {(outage.external_id, s.segment_hash): s for outage in saved
                    for s in outage.segments if s.status == "active"}
        skipped = Counter()
        recipients = set()
        ready = 0
        seen = set()
        for event in events:
            if not event.schedule_complete:
                skipped[event.problem or "incomplete"] += 1
                continue
            for segment in event.segments:
                key = plan_key(segment)
                if key in seen:
                    skipped["duplicate"] += 1
                    continue
                seen.add(key)
                if not start <= segment.event_date <= end or interval_bounds(segment, started.tzinfo)[1] <= started:
                    skipped["expired_or_outside"] += 1
                    continue
                stored = existing.get((event.external_id, segment.segment_hash))
                history = copies[key].copy()
                if stored and (stored.location_data or {}).get("restrictions", "") == (
                    segment.location_data or {}
                ).get("restrictions", ""):
                    history.append([stored.id, stored.version])
                notified = await repo.last_deliveries(session, history)
                for user in await self._find_notification_targets(session, segment):
                    if user.id in notified:
                        skipped["already_sent"] += 1
                    elif user.is_active:
                        ready += 1
                        recipients.add(user.id)
        metrics.update(recipients=len(recipients), ready=ready, deferred=0, skipped=dict(skipped))
        return SyncResult(len(events), sum(len(e.segments) for e in events), 0, dry_run=True, metrics=metrics)

    async def send_today_reminders(self) -> int:
        return (await self._send_confirmed(reminder=True)).sent

    async def notify_known_segments_for_user(self, telegram_id: int) -> int:
        return (await self._send_confirmed(telegram_id=telegram_id)).sent

    async def _send_confirmed(self, *, telegram_id=None, reminder=False) -> _DeliveryStats:
        stats = _DeliveryStats()
        async with _delivery_lock, self.session_factory() as session:
            check = await repo.last_source_check(session, source="chechenenergo")
            now = datetime.now(self.settings.tz)
            snapshot = fresh_snapshot(check, now)
            if not snapshot or not check.started_at or self.session_factory in unavailable:
                return stats
            versions = snapshot.get("confirmed", {})
            target = None
            if telegram_id is not None:
                target = await repo.get_user_by_telegram_id(session, telegram_id)
                if not target or not target.is_active:
                    return stats
            for segment in await repo.confirmed_segments(session, versions):
                info = versions[str(segment.id)]
                begin, finish = interval_bounds(segment, now.tzinfo)
                if finish <= now or (reminder and (begin.date() != now.date() or begin <= now)):
                    continue
                if not snapshot["from"] <= str(segment.event_date) <= snapshot["through"]:
                    continue
                if target:
                    matched = await repo.find_matching_zone_subscriptions(session, segment, user_id=target.id)
                    targets = {target: ([], matched[target])} if target in matched else {}
                    kind = NotificationType.BACKFILL
                else:
                    targets = await self._find_notification_targets(session, segment)
                    kind = NotificationType.INITIAL if info["initial"] else NotificationType.UPDATE
                    if reminder:
                        kind = NotificationType.REMINDER
                if not targets:
                    continue
                notified = await repo.last_deliveries(session, info["copies"])
                for user, (addresses, zones) in targets.items():
                    if not target:
                        zones = [z for z in zones if z.created_at <= check.checked_at]
                        addresses = [a for a in addresses if a.created_at <= check.checked_at]
                        if not zones and not addresses:
                            continue
                    last = notified.get(user.id)
                    if not user.is_active or (last and (not reminder or now - last < timedelta(hours=4))):
                        continue
                    delivered = await self._deliver_to_user(
                        session, user, segment, addresses, zones, kind, stats, check=check
                    )
                    stats.sent += delivered
                    if delivered or not user.is_active:
                        await session.commit()
        if stats.failed and self.log_hub:
            await self.log_hub.record_event(
                "WARNING", "sync", f"Не доставлено уведомлений: {stats.failed}.",
                details={"failed": stats.failed}, notify_telegram=False,
            )
        return stats

    async def _deliver_to_user(
        self,
        session: AsyncSession,
        user: User,
        segment: OutageSegment,
        addresses: list[UserAddress],
        zones: list[UserZoneSubscription],
        notification_type: NotificationType,
        stats: _DeliveryStats | None = None,
        *, check,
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
        text = format_segment_message(segment, titles, zone_names, kind=kind)
        try:
            for attempt in range(2):
                latest = await repo.latest_check_id(session)
                now = datetime.now(self.settings.tz)
                begin, finish = interval_bounds(segment, now.tzinfo)
                if (
                    latest != check.id or self.session_factory in unavailable or not fresh_snapshot(check, now)
                    or now >= finish or (notification_type == NotificationType.REMINDER and now >= begin)
                ):
                    await session.delete(notification)
                    await session.flush()
                    return 0
                silent = is_silent_delivery(user, segment, notification_type, now)
                send_kwargs = {"disable_notification": True} if silent else {}
                try:
                    await self.bot.send_message(user.telegram_id, text, **send_kwargs)
                    notification.sent_at = datetime.now(self.settings.tz)
                    return 1
                except TelegramRetryAfter as exc:
                    if attempt or exc.retry_after > 30:
                        raise
                    await asyncio.sleep(exc.retry_after)
        except TelegramForbiddenError:
            user.is_active = False
            logger.info("User telegram_id=%s blocked the bot; marked inactive", user.telegram_id)
        except (TelegramAPIError, ClientError, OSError) as exc:
            logger.warning("Delivery failed for telegram_id=%s: %s", user.telegram_id, type(exc).__name__)
            # Освобождаем уникальный ключ для следующей попытки доставки.
            await session.delete(notification)
            await session.flush()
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
