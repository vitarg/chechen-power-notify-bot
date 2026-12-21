from __future__ import annotations

import logging
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from itertools import combinations
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.admin.logging_hub import AdminLogHub
from app.admin.streets import unmatched_streets
from app.config import Settings
from app.db import repositories as repo
from app.db.models import (
    AdminLog,
    Broadcast,
    MetricSnapshot,
    Notification,
    Outage,
    OutageSegment,
    SourceCheck,
    User,
)
from app.sources.district_coverage import district_coverage
from app.sources.notice_streets import parse_notice_streets
from app.subscriptions.places import match_notice_places
from app.subscriptions.reference import DISTRICT_FULL_PREFIX, subscription_kind

_SUBSCRIPTION_KIND_LABELS: tuple[tuple[str, str], ...] = (
    ("district", "Районы"),
    ("settlement", "Населённые пункты"),
    ("street", "Улицы Грозного"),
    ("zone", "Прочие зоны"),
)

logger = logging.getLogger(__name__)

_CHANNEL_CACHE_TTL = 60.0
_channel_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def clear_channel_cache() -> None:
    _channel_cache.clear()


async def fetch_channel_info(bot: Bot | None, settings: Settings) -> dict[str, Any]:
    channel_id = settings.channel_id
    if not channel_id:
        return {
            "configured": False,
            "channelId": None,
            "title": None,
            "username": None,
            "subscribers": None,
            "error": None,
        }

    now = time.monotonic()
    cached = _channel_cache.get(channel_id)
    if cached and (now - cached[0]) < _CHANNEL_CACHE_TTL:
        return dict(cached[1])

    if bot is None:
        return {
            "configured": True,
            "channelId": channel_id,
            "title": None,
            "username": None,
            "subscribers": None,
            "error": "Бот не инициализирован",
        }

    target: int | str = int(channel_id) if channel_id.lstrip("-").isdigit() else channel_id
    try:
        subscribers = await bot.get_chat_member_count(target)
        title = None
        username = None
        try:
            chat = await bot.get_chat(target)
            title = getattr(chat, "title", None)
            username = getattr(chat, "username", None)
        except TelegramAPIError:
            pass
        result = {
            "configured": True,
            "channelId": channel_id,
            "title": title,
            "username": username,
            "subscribers": int(subscribers),
            "error": None,
        }
        _channel_cache[channel_id] = (now, result)
        return dict(result)
    except TelegramAPIError as exc:
        logger.warning("Failed to fetch channel subscriber count for %s: %s", channel_id, exc)
        return {
            "configured": True,
            "channelId": channel_id,
            "title": None,
            "username": None,
            "subscribers": None,
            "error": str(exc),
        }


def users_by_start_source_query():
    source = func.nullif(User.start_source, "").label("source")
    total = func.count().label("total")
    return (
        select(
            source,
            total,
            func.count().filter(User.is_active).label("active"),
            func.count().filter(User.is_active, User.zone_subscriptions.any()).label("activeWithZones"),
        )
        .group_by(source)
        .order_by(total.desc(), source.asc().nulls_last())
    )


async def get_overview_stats(
    session: AsyncSession,
    *,
    bot: Bot | None,
    settings: Settings,
) -> dict[str, Any]:
    now = datetime.now(settings.tz)
    since_24h = now - timedelta(hours=24)
    since_7d = now - timedelta(days=7)
    since_30d = now - timedelta(days=30)

    users = list(
        await session.scalars(
            select(User).options(
                selectinload(User.zone_subscriptions),
                selectinload(User.addresses),
            )
        )
    )

    source_rows = await session.execute(users_by_start_source_query())
    total_users = len(users)
    active_users = sum(1 for u in users if u.is_active)
    inactive_users = total_users - active_users
    new_24h = sum(1 for u in users if u.created_at and _to_tz(u.created_at, settings) >= since_24h)
    new_7d = sum(1 for u in users if u.created_at and _to_tz(u.created_at, settings) >= since_7d)
    new_30d = sum(1 for u in users if u.created_at and _to_tz(u.created_at, settings) >= since_30d)
    users_with_addresses = sum(1 for u in users if u.addresses)
    total_addresses = sum(len(u.addresses) for u in users)

    # Распределение подписок по зонам/районам и категориям
    zone_counts: Counter[str] = Counter()
    zone_display_names: dict[str, Counter[str]] = defaultdict(Counter)
    kind_counts: Counter[str] = Counter()
    kind_users: dict[str, set[int]] = defaultdict(set)
    pair_counts: Counter[tuple[str, str]] = Counter()
    bucket_counts = {"0": 0, "1": 0, "2": 0, "3": 0, "4+": 0}
    subscribed_users = 0
    multi_zone_users = 0
    total_subscriptions = 0

    for user in users:
        subs = user.zone_subscriptions
        count = len(subs)
        total_subscriptions += count
        if count == 0:
            bucket_counts["0"] += 1
        elif count == 1:
            bucket_counts["1"] += 1
            subscribed_users += 1
        elif count == 2:
            bucket_counts["2"] += 1
            subscribed_users += 1
            multi_zone_users += 1
        elif count == 3:
            bucket_counts["3"] += 1
            subscribed_users += 1
            multi_zone_users += 1
        else:
            bucket_counts["4+"] += 1
            subscribed_users += 1
            multi_zone_users += 1

        unique_norms = sorted({s.normalized_name for s in subs})
        for sub in subs:
            zone_counts[sub.normalized_name] += 1
            zone_display_names[sub.normalized_name][sub.display_name] += 1
            kind = subscription_kind(sub.normalized_name)
            kind_counts[kind] += 1
            kind_users[kind].add(user.id)
        if len(unique_norms) >= 2:
            for a, b in combinations(unique_norms[:10], 2):
                pair_counts[(a, b)] += 1

    def best_label(norm: str) -> str:
        counter = zone_display_names.get(norm)
        label = counter.most_common(1)[0][0] if counter else norm
        if norm.startswith(DISTRICT_FULL_PREFIX):
            return f"{label} (только весь)"
        return label

    top_zones = [
        {
            "normalizedName": norm,
            "name": best_label(norm),
            "subscribers": count,
            "sharePct": round((count / subscribed_users) * 100, 1) if subscribed_users else 0.0,
        }
        for norm, count in zone_counts.most_common(25)
    ]

    popular_pairs = [
        {
            "zones": [best_label(a), best_label(b)],
            "users": count,
        }
        for (a, b), count in pair_counts.most_common(8)
        if count >= 1
    ]

    by_kind = [
        {
            "kind": kind,
            "label": label,
            "count": kind_counts.get(kind, 0),
            "users": len(kind_users.get(kind, ())),
            "sharePct": round((kind_counts.get(kind, 0) / total_subscriptions) * 100, 1)
            if total_subscriptions
            else 0.0,
        }
        for kind, label in _SUBSCRIPTION_KIND_LABELS
    ]

    distribution = [
        {"bucket": "0", "label": "Без подписок", "count": bucket_counts["0"]},
        {"bucket": "1", "label": "1 район / зона", "count": bucket_counts["1"]},
        {"bucket": "2", "label": "2 района / зоны", "count": bucket_counts["2"]},
        {"bucket": "3", "label": "3 района / зоны", "count": bucket_counts["3"]},
        {"bucket": "4+", "label": "4+ районов / зон", "count": bucket_counts["4+"]},
    ]

    # Уведомления и отключения
    total_notifications = await session.scalar(select(func.count(Notification.id))) or 0
    notifications_24h = (
        await session.scalar(select(func.count(Notification.id)).where(Notification.sent_at >= since_24h)) or 0
    )
    notifications_7d = (
        await session.scalar(select(func.count(Notification.id)).where(Notification.sent_at >= since_7d)) or 0
    )
    type_rows = await session.execute(
        select(Notification.notification_type, func.count(Notification.id)).group_by(Notification.notification_type)
    )
    by_type = {row[0]: int(row[1]) for row in type_rows.all()}

    outages_total = await session.scalar(select(func.count(Outage.id))) or 0
    active_segments = (
        await session.scalar(select(func.count(OutageSegment.id)).where(OutageSegment.status == "active")) or 0
    )

    # Источник
    last_check = await repo.last_source_check(session)
    source_info = None
    if last_check is not None:
        source_info = {
            "status": last_check.status,
            "checkedAt": last_check.checked_at.isoformat() if last_check.checked_at else None,
            "lastSuccessAt": last_check.last_success_at.isoformat() if last_check.last_success_at else None,
            "consecutiveErrors": last_check.consecutive_errors,
            "errorMessage": last_check.error_message,
        }

    # Канал + дельта по снимкам
    channel = await fetch_channel_info(bot, settings)
    channel["delta24h"] = None
    channel["delta7d"] = None
    if channel["subscribers"] is not None:
        snap_24h = await session.scalar(
            select(MetricSnapshot)
            .where(
                MetricSnapshot.recorded_at <= since_24h,
                MetricSnapshot.channel_subscribers.is_not(None),
            )
            .order_by(MetricSnapshot.recorded_at.desc())
            .limit(1)
        )
        snap_7d = await session.scalar(
            select(MetricSnapshot)
            .where(
                MetricSnapshot.recorded_at <= since_7d,
                MetricSnapshot.channel_subscribers.is_not(None),
            )
            .order_by(MetricSnapshot.recorded_at.desc())
            .limit(1)
        )
        if snap_24h is not None and snap_24h.channel_subscribers is not None:
            channel["delta24h"] = channel["subscribers"] - snap_24h.channel_subscribers
        if snap_7d is not None and snap_7d.channel_subscribers is not None:
            channel["delta7d"] = channel["subscribers"] - snap_7d.channel_subscribers

    return {
        "generatedAt": now.isoformat(),
        "bot": {
            "totalUsers": total_users,
            "byStartSource": [dict(row) for row in source_rows.mappings()],
            "activeUsers": active_users,
            "inactiveUsers": inactive_users,
            "newLast24h": new_24h,
            "newLast7d": new_7d,
            "newLast30d": new_30d,
            "subscribedUsers": subscribed_users,
            "withoutSubscriptions": total_users - subscribed_users,
            "usersWithAddresses": users_with_addresses,
            "totalAddresses": total_addresses,
        },
        "channel": channel,
        "subscriptions": {
            "totalSubscriptions": total_subscriptions,
            "uniqueZones": len(zone_counts),
            "avgPerSubscribedUser": round(total_subscriptions / subscribed_users, 2) if subscribed_users else 0.0,
            "multiZoneUsers": multi_zone_users,
            "multiZoneSharePct": round((multi_zone_users / subscribed_users) * 100, 1) if subscribed_users else 0.0,
            "byKind": by_kind,
            "distribution": distribution,
            "topZones": top_zones,
            "popularPairs": popular_pairs,
        },
        "notifications": {
            "total": int(total_notifications),
            "last24h": int(notifications_24h),
            "last7d": int(notifications_7d),
            "byType": by_type,
            "outagesTotal": int(outages_total),
            "activeSegments": int(active_segments),
        },
        "source": source_info,
    }


async def get_timeseries(
    session: AsyncSession,
    *,
    settings: Settings,
    days: int = 30,
) -> dict[str, Any]:
    days = max(7, min(days, 90))
    now = datetime.now(settings.tz)
    today = now.date()
    start_day = today - timedelta(days=days - 1)
    start_dt = datetime.combine(start_day, datetime.min.time(), tzinfo=settings.tz)

    day_list = [start_day + timedelta(days=offset) for offset in range(days)]
    day_keys = [d.isoformat() for d in day_list]

    # Новые и суммарные пользователи бота по дням
    users_created = list(await session.scalars(select(User.created_at)))
    base_users = 0
    new_users_by_day: Counter[str] = Counter()
    for created_at in users_created:
        if created_at is None:
            continue
        local_dt = _to_tz(created_at, settings)
        d = local_dt.date()
        if d < start_day:
            base_users += 1
        elif d <= today:
            new_users_by_day[d.isoformat()] += 1

    # Уведомления по дням
    notif_dates = list(
        await session.scalars(select(Notification.sent_at).where(Notification.sent_at >= start_dt))
    )
    notifs_by_day: Counter[str] = Counter()
    for sent_at in notif_dates:
        if sent_at is None:
            continue
        d_str = _to_tz(sent_at, settings).date().isoformat()
        notifs_by_day[d_str] += 1

    # Снимки метрик (берём последний снимок за каждый день)
    snapshots = list(
        await session.scalars(
            select(MetricSnapshot)
            .where(MetricSnapshot.recorded_at >= start_dt)
            .order_by(MetricSnapshot.recorded_at.asc())
        )
    )
    channel_by_day: dict[str, int] = {}
    subscribed_by_day: dict[str, int] = {}
    multi_by_day: dict[str, int] = {}
    for snap in snapshots:
        d_str = _to_tz(snap.recorded_at, settings).date().isoformat()
        if snap.channel_subscribers is not None:
            channel_by_day[d_str] = snap.channel_subscribers
        subscribed_by_day[d_str] = snap.subscribed_users
        multi_by_day[d_str] = snap.multi_zone_users

    points = []
    running_users = base_users
    for key in day_keys:
        new_u = new_users_by_day.get(key, 0)
        running_users += new_u
        points.append(
            {
                "date": key,
                "newUsers": new_u,
                "totalUsers": running_users,
                "notifications": notifs_by_day.get(key, 0),
                "channelSubscribers": channel_by_day.get(key),
                "subscribedUsers": subscribed_by_day.get(key),
                "multiZoneUsers": multi_by_day.get(key),
            }
        )

    return {
        "days": days,
        "points": points,
    }


async def list_users(
    session: AsyncSession,
    *,
    query: str | None = None,
    filter_mode: str = "all",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    q = (query or "").strip().lower()

    users = list(
        await session.scalars(
            select(User)
            .options(selectinload(User.zone_subscriptions), selectinload(User.addresses))
            .order_by(User.created_at.desc(), User.id.desc())
        )
    )

    # Количество уведомлений по user_id
    notif_rows = await session.execute(
        select(Notification.user_id, func.count(Notification.id)).group_by(Notification.user_id)
    )
    notif_counts = {int(row[0]): int(row[1]) for row in notif_rows.all()}

    filtered: list[User] = []
    for user in users:
        zone_count = len(user.zone_subscriptions)
        if filter_mode == "subscribed" and zone_count < 1:
            continue
        if filter_mode == "multi_zone" and zone_count < 2:
            continue
        if filter_mode == "no_subs" and zone_count > 0:
            continue
        if filter_mode == "inactive" and user.is_active:
            continue

        if q:
            haystack_parts = [
                str(user.telegram_id),
                (user.first_name or "").lower(),
                (user.username or "").lower(),
                *(s.display_name.lower() for s in user.zone_subscriptions),
            ]
            if not any(q in part for part in haystack_parts):
                continue
        filtered.append(user)

    total = len(filtered)
    page = filtered[offset : offset + limit]
    items = [
        {
            "id": u.id,
            "telegramId": u.telegram_id,
            "firstName": u.first_name,
            "username": u.username,
            "isActive": u.is_active,
            "createdAt": u.created_at.isoformat() if u.created_at else None,
            "updatedAt": u.updated_at.isoformat() if u.updated_at else None,
            "zones": [s.display_name for s in sorted(u.zone_subscriptions, key=lambda x: x.display_name)],
            "zonesCount": len(u.zone_subscriptions),
            "addressesCount": len(u.addresses),
            "notificationsCount": notif_counts.get(u.id, 0),
        }
        for u in page
    ]
    return {"total": total, "limit": limit, "offset": offset, "items": items}


async def list_logs(
    session: AsyncSession,
    log_hub: AdminLogHub,
    *,
    level: str | None = None,
    category: str | None = None,
    query: str | None = None,
    source: str = "all",
    limit: int = 100,
) -> dict[str, Any]:
    limit = max(1, min(limit, 300))
    items: list[dict[str, Any]] = []

    if source in {"all", "memory"}:
        items.extend(
            log_hub.recent_memory_logs(level=level, category=category, query=query, limit=limit)
        )

    if source in {"all", "db"}:
        stmt = select(AdminLog).order_by(desc(AdminLog.created_at), desc(AdminLog.id)).limit(limit)
        if level and level.upper() != "ALL":
            stmt = stmt.where(AdminLog.level == level.upper())
        if category and category.lower() != "all":
            stmt = stmt.where(AdminLog.category == category.lower())
        db_logs = list(await session.scalars(stmt))
        q = query.strip().lower() if query and query.strip() else None
        for row in db_logs:
            if q and q not in row.message.lower() and q not in row.logger_name.lower():
                continue
            items.append(
                {
                    "id": row.id,
                    "timestamp": row.created_at.isoformat() if row.created_at else "",
                    "level": row.level,
                    "category": row.category,
                    "logger": row.logger_name,
                    "message": row.message,
                    "details": row.details,
                    "source": "db",
                }
            )

    # Убираем дубли (если событие есть и в memory, и в db) и сортируем по времени убыв.
    seen: set[tuple[str, str, str]] = set()
    unique: list[dict[str, Any]] = []
    items.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    for item in items:
        key = (item.get("timestamp", "")[:19], item.get("level", ""), item.get("message", "")[:120])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
        if len(unique) >= limit:
            break

    return {"items": unique, "total": len(unique)}


async def list_source_checks(session: AsyncSession, limit: int = 15) -> list[dict[str, Any]]:
    checks = list(
        await session.scalars(
            select(SourceCheck).order_by(SourceCheck.checked_at.desc(), SourceCheck.id.desc()).limit(limit)
        )
    )
    return [
        {
            "id": c.id,
            "source": c.source,
            "status": c.status,
            "checkedAt": c.checked_at.isoformat() if c.checked_at else None,
            "lastSuccessAt": c.last_success_at.isoformat() if c.last_success_at else None,
            "consecutiveErrors": c.consecutive_errors,
            "errorMessage": c.error_message,
            "metrics": {k: v for k, v in (c.poll_details or {}).items() if k != "ids"},
        }
        for c in checks
    ]


async def list_broadcasts(session: AsyncSession, limit: int = 20) -> list[dict[str, Any]]:
    rows = list(
        await session.scalars(
            select(Broadcast).order_by(Broadcast.created_at.desc(), Broadcast.id.desc()).limit(limit)
        )
    )
    return [
        {
            "id": b.id,
            "adminTelegramId": b.admin_telegram_id,
            "text": b.text,
            "status": b.status,
            "sentCount": b.sent_count,
            "createdAt": b.created_at.isoformat() if b.created_at else None,
            "sentAt": b.sent_at.isoformat() if b.sent_at else None,
        }
        for b in rows
    ]


async def execute_broadcast(
    session: AsyncSession,
    *,
    bot: Bot,
    admin_telegram_id: int,
    text: str,
    settings: Settings,
    log_hub: AdminLogHub | None = None,
) -> dict[str, Any]:
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Текст рассылки пустой")
    broadcast = await repo.create_broadcast(session, admin_telegram_id, clean_text)
    users = await repo.get_all_active_users(session)
    sent = 0
    failed = 0
    deactivated = 0

    for user in users:
        try:
            await bot.send_message(user.telegram_id, clean_text)
            sent += 1
        except TelegramForbiddenError:
            user.is_active = False
            failed += 1
            deactivated += 1
        except TelegramAPIError as exc:
            logger.warning("Broadcast failed for telegram_id=%s: %s", user.telegram_id, exc)
            failed += 1

    broadcast.status = "sent"
    broadcast.sent_count = sent
    broadcast.sent_at = datetime.now(settings.tz)
    await session.commit()

    if log_hub is not None:
        await log_hub.record_event(
            "INFO",
            "broadcast",
            f"Рассылка #{broadcast.id} завершена: доставлено {sent}, ошибок {failed} (деактивировано {deactivated}).",
            details={"broadcast_id": broadcast.id, "sent": sent, "failed": failed, "deactivated": deactivated},
            notify_telegram=True,
        )

    return {
        "id": broadcast.id,
        "status": broadcast.status,
        "sentCount": sent,
        "failedCount": failed,
        "deactivatedCount": deactivated,
        "sentAt": broadcast.sent_at.isoformat(),
    }


async def record_metrics_snapshot(
    session: AsyncSession,
    *,
    bot: Bot | None,
    settings: Settings,
) -> MetricSnapshot:
    users = list(await session.scalars(select(User).options(selectinload(User.zone_subscriptions))))
    total_users = len(users)
    active_users = sum(1 for u in users if u.is_active)
    subscribed_users = sum(1 for u in users if len(u.zone_subscriptions) >= 1)
    multi_zone_users = sum(1 for u in users if len(u.zone_subscriptions) >= 2)
    total_subscriptions = sum(len(u.zone_subscriptions) for u in users)
    channel = await fetch_channel_info(bot, settings)

    snapshot = MetricSnapshot(
        recorded_at=datetime.now(settings.tz),
        total_users=total_users,
        active_users=active_users,
        subscribed_users=subscribed_users,
        multi_zone_users=multi_zone_users,
        total_subscriptions=total_subscriptions,
        channel_subscribers=channel.get("subscribers"),
    )
    session.add(snapshot)
    await session.commit()
    return snapshot


def find_unmatched_segments(segments: list[Any], *, limit: int = 30) -> dict[str, Any]:
    """Возвращает недавние сегменты, где не нашлось ни района, ни населённого пункта, ни улицы."""
    limit = max(1, min(limit, 100))
    unmatched: list[dict[str, Any]] = []
    unmatched_count = 0
    for seg in segments:
        raw_zone = getattr(seg, "raw_zone", "") or ""
        if (
            district_coverage(raw_zone)["districtIds"]
            or match_notice_places(raw_zone)
            or parse_notice_streets(raw_zone, include_aliases=True)
        ):
            continue
        unmatched_count += 1
        if len(unmatched) < limit:
            starts_at = getattr(seg, "starts_at", None)
            ends_at = getattr(seg, "ends_at", None)
            event_date = getattr(seg, "event_date", None)
            unmatched.append(
                {
                    "id": getattr(seg, "id", None),
                    "eventDate": event_date.isoformat() if event_date else None,
                    "startsAt": starts_at.strftime("%H:%M") if starts_at else None,
                    "endsAt": ends_at.strftime("%H:%M") if ends_at else None,
                    "durationText": getattr(seg, "duration_text", None),
                    "rawZone": raw_zone,
                    "locality": getattr(seg, "locality", None),
                    "landmarks": list(getattr(seg, "landmarks", None) or ()),
                }
            )
    return {
        "scanned": len(segments),
        "unmatchedCount": unmatched_count,
        "items": unmatched,
    }


async def list_unmatched_segments(
    session: AsyncSession,
    *,
    limit: int = 30,
    scan_limit: int = 300,
) -> dict[str, Any]:
    segments = list(
        await session.scalars(
            select(OutageSegment)
            .where(OutageSegment.status == "active")
            .order_by(OutageSegment.event_date.desc(), OutageSegment.id.desc())
            .limit(scan_limit)
        )
    )
    return find_unmatched_segments(segments, limit=limit)


async def list_unmatched_streets(session: AsyncSession, *, today: date, days: int) -> dict[str, Any]:
    query = (
        select(OutageSegment.event_date, OutageSegment.raw_zone, Outage.source_url)
        .join(Outage, OutageSegment.outage_id == Outage.id)
        .where(
            OutageSegment.status == "active",
            OutageSegment.event_date.between(today - timedelta(days=days - 1), today),
        )
        .order_by(OutageSegment.event_date.desc(), OutageSegment.id.desc())
    )
    rows = list(await session.execute(query))
    return {"days": days, "scanned": len(rows), "items": unmatched_streets(rows)}


def _to_tz(dt: datetime, settings: Settings) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=settings.tz)
    return dt.astimezone(settings.tz)
