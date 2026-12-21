from datetime import datetime, timedelta

from apscheduler.triggers.combining import OrTrigger
from apscheduler.triggers.cron import CronTrigger

from app.domain import SourceCheckStatus

unavailable: set = set()


def source_sync_trigger(timezone) -> OrTrigger:
    return OrTrigger(
        [
            CronTrigger(hour="6-21", minute="*/10", timezone=timezone),
            CronTrigger(hour="0-5,22-23", minute="0,30", timezone=timezone),
        ]
    )


def next_poll(started: datetime, timezone) -> datetime:
    return source_sync_trigger(timezone).get_next_fire_time(None, started + timedelta(microseconds=1))


def fresh_snapshot(check, now: datetime) -> dict | None:
    if check is None or check.status != SourceCheckStatus.SUCCESS:
        return None
    snapshot = check.map_snapshot
    if not snapshot or snapshot.get("scope") != "all-territories":
        return None
    if now >= next_poll(check.started_at or check.checked_at, now.tzinfo):
        return None
    return snapshot


def interval_bounds(segment, tz) -> tuple[datetime, datetime]:
    start = datetime.combine(segment.event_date, segment.starts_at, tz)
    if segment.ends_at is None:
        # Единственный поддерживаемый диапазон длительности — 1,5–2 часа.
        return start, start + timedelta(minutes=90)
    end = datetime.combine(segment.event_date, segment.ends_at, tz)
    if end < start:
        end += timedelta(days=1)
    return start, end


def plan_key(segment) -> tuple:
    data = segment.location_data or {}
    return (segment.segment_hash, tuple(data.get("terms", [])), data.get("restrictions", ""))
