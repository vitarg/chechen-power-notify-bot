from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.domain import NotificationType

QUIET_HOURS_PRESETS: tuple[tuple[str, int, int], ...] = (
    ("22:00–08:00", 22, 8),
    ("23:00–07:00", 23, 7),
    ("21:00–09:00", 21, 9),
)


def validate_quiet_hours(start: int | None, end: int | None) -> tuple[int | None, int | None]:
    if start is None and end is None:
        return None, None
    if start is None or end is None:
        raise ValueError("quiet_hours_both_required")
    if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) or not isinstance(end, int):
        raise ValueError("invalid_quiet_hours")
    if not (0 <= start <= 23 and 0 <= end <= 23) or start == end:
        raise ValueError("invalid_quiet_hours")
    return start, end


def is_in_quiet_hours(now_hour: int, start: int | None, end: int | None) -> bool:
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= now_hour < end
    return now_hour >= start or now_hour < end


def quiet_until(user, at: datetime) -> datetime | None:
    if not is_in_quiet_hours(at.hour, user.quiet_hours_start, user.quiet_hours_end):
        return None
    end = at.replace(hour=user.quiet_hours_end, minute=0, second=0, microsecond=0)
    return end if end > at else end + timedelta(days=1)


def reminder_time(user, start: datetime) -> datetime | None:
    due = start - timedelta(hours=1)
    if end := quiet_until(user, due):
        if start - end >= timedelta(minutes=30):
            return end
        due = start.replace(hour=20, minute=0, second=0, microsecond=0)
        if due >= start:
            due -= timedelta(days=1)
        if quiet_until(user, due) or not timedelta(minutes=30) <= start - due < timedelta(days=1):
            return None
    return due


def should_skip_notification(user: Any, notification_type: NotificationType) -> bool:
    """Возвращает True, если пользователь отключил данный тип уведомлений."""
    if notification_type == NotificationType.REMINDER:
        return not bool(getattr(user, "reminders_enabled", True))
    return False


def is_silent_delivery(
    user: Any,
    segment: Any,
    notification_type: NotificationType,
    now: datetime,
) -> bool:
    return is_in_quiet_hours(now.hour, 23, 7) or is_in_quiet_hours(
        now.hour, getattr(user, "quiet_hours_start", None), getattr(user, "quiet_hours_end", None)
    )


def format_quiet_hours(start: int | None, end: int | None) -> str:
    if start is None or end is None:
        return "выключены"
    return f"{start:02d}:00–{end:02d}:00"


def serialize_notification_settings(user: Any | None) -> dict[str, Any]:
    if user is None:
        return {
            "version": 0,
            "remindersEnabled": True,
            "quietHoursStart": 22,
            "quietHoursEnd": 8,
        }
    return {
        "version": user.settings_version,
        "remindersEnabled": bool(getattr(user, "reminders_enabled", True)),
        "quietHoursStart": getattr(user, "quiet_hours_start", None),
        "quietHoursEnd": getattr(user, "quiet_hours_end", None),
    }
