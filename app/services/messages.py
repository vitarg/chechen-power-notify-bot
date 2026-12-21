from __future__ import annotations

from datetime import date, time, timedelta

from app.db.models import Notification, OutageSegment, UserAddress
from app.domain import NotificationType

NOTIFICATION_LABELS = {
    NotificationType.INITIAL: "Плановое отключение",
    NotificationType.REMINDER: "Напоминание о плановом отключении",
    NotificationType.UPDATE: "Обновление по плановому отключению",
    NotificationType.BACKFILL: "Уже известное плановое отключение",
}

MONTHS = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}


def format_interval(start: time, end: time | None, duration_text: str | None) -> str:
    if end is None:
        return f"с {start:%H:%M}, ориентировочно на {duration_text}"
    return f"{start:%H:%M}–{end:%H:%M}"


def source_excerpt(body: str, footer: str) -> str:
    limit = 4096 - len(footer) - 2
    if len(body) > limit:
        body = body[:limit - 1].rstrip() + "…"
    return f"{body}\n\n{footer}"


def format_segment_message(
    segment: OutageSegment,
    address_titles: list[str],
    zone_names: list[str],
    *,
    kind: str = "Плановое отключение",
) -> str:
    targets: list[str] = []
    if address_titles:
        addresses = ", ".join(address_titles)
        address_line = "Затронутые адреса" if len(address_titles) > 1 else "Адрес"
        targets.append(f"{address_line}: {addresses}")
    if zone_names:
        zones = ", ".join(zone_names)
        zone_line = "Подписки на зоны" if len(zone_names) > 1 else "Подписка на зону"
        targets.append(f"{zone_line}: {zones}")
    interval = format_interval(segment.starts_at, segment.ends_at, segment.duration_text)
    when = f"{format_date(segment.event_date)} · {interval}"
    if segment.ends_at is not None and segment.ends_at < segment.starts_at:
        tomorrow = format_date(segment.event_date + timedelta(days=1))
        when = f"{format_date(segment.event_date)} {segment.starts_at:%H:%M} – {tomorrow} {segment.ends_at:%H:%M}"
    area = "\n".join([*targets, f"Зона: {segment.raw_zone}"])
    return source_excerpt(f"{kind}\n{when}\n\n{area}", "Источник: Чеченэнерго")


def format_address_confirmation(address: UserAddress | None, parsed_text: str, fields: dict[str, str | None]) -> str:
    del address
    lines = ["Я понял адрес так:"]
    lines.append(f"Населенный пункт: {fields.get('locality') or 'не распознан'}")
    lines.append(f"Улица: {fields.get('street') or 'не распознана'}")
    lines.append("")
    if fields.get("confidence") in {"low", "medium"}:
        lines.append("Так можно сохранить, но уведомления могут быть шире, чем ожидается.")
    lines.append(f"Исходный адрес: {parsed_text}")
    return "\n".join(lines)


def format_date(value: date) -> str:
    return f"{value.day} {MONTHS[value.month]} {value.year}"


def format_history_item(notification: Notification) -> str:
    targets = [f"адреса: {', '.join(notification.address_titles)}"] if notification.address_titles else []
    if notification.zone_names:
        targets.append(f"зоны: {', '.join(notification.zone_names)}")
    kind = NOTIFICATION_LABELS.get(notification.notification_type, "Уведомление")
    return "\n".join([f"{notification.sent_at:%d.%m.%Y %H:%M} · {kind}", *targets])
