from __future__ import annotations

from datetime import datetime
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
    """Определяет, нужно ли доставить уведомление без звука в тихие часы.

    Срочные уведомления (INITIAL/UPDATE на сегодня) доставляются со звуком.
    Несрочные уведомления (BACKFILL, REMINDER, INITIAL/UPDATE на будущие даты)
    в пределах тихих часов доставляются тихо (disable_notification=True).
    """
    start = getattr(user, "quiet_hours_start", None)
    end = getattr(user, "quiet_hours_end", None)
    if not is_in_quiet_hours(now.hour, start, end):
        return False
    if notification_type in {NotificationType.BACKFILL, NotificationType.REMINDER}:
        return True
    event_date = getattr(segment, "event_date", None)
    if event_date is not None and event_date > now.date():
        return True
    return False


def format_quiet_hours(start: int | None, end: int | None) -> str:
    if start is None or end is None:
        return "выключены"
    return f"{start:02d}:00–{end:02d}:00"


def serialize_notification_settings(user: Any | None) -> dict[str, Any]:
    if user is None:
        return {
            "remindersEnabled": True,
            "quietHoursStart": None,
            "quietHoursEnd": None,
        }
    return {
        "remindersEnabled": bool(getattr(user, "reminders_enabled", True)),
        "quietHoursStart": getattr(user, "quiet_hours_start", None),
        "quietHoursEnd": getattr(user, "quiet_hours_end", None),
    }
