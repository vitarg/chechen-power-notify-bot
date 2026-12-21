"""On-demand report for /stats. No separate counters or scheduled aggregation."""

from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db.models import NotificationLog, Outage, OutageSegment, SourceCheck


async def notification_report(session, now: datetime, lookahead_days: int) -> str:
    since = now - timedelta(days=30)
    eligible, reached, attempted = set(), set(), set()
    counts = Counter()
    # A plan starting in the reporting period can have been announced a month earlier.
    logs = await session.stream(
        select(
            NotificationLog.user_id,
            NotificationLog.status,
            NotificationLog.created_at,
            NotificationLog.due_at,
            NotificationLog.accepted_at,
            NotificationLog.parts,
            NotificationLog.attempts,
        ).where(
            NotificationLog.notification_type != "broadcast",
            NotificationLog.due_at >= since - timedelta(days=lookahead_days + 1),
        )
    )
    async for row in logs:
        if row.attempts and since <= row.created_at <= now:
            counts["requests"] += 1  # Each retry has its own row, attempts is cumulative.
            counts[row.status] += 1
            if row.status == "sent":
                counts["reminders"] += any(p.get("kind") == "reminder" for p in row.parts)
                counts["backfills"] += any(p.get("kind") == "backfill" for p in row.parts)
                period = "day" if 6 <= row.due_at.astimezone(now.tzinfo).hour < 22 else "night"
                counts[period] += 1
                counts[period + "_delay"] += (row.accepted_at - row.due_at).total_seconds()
        for p in row.parts:
            start = datetime.fromisoformat(p["start"])
            if not since <= start <= now:
                continue
            pair = (row.user_id, p["start"], p["end"])
            if row.status == "eligible":
                eligible.add(pair)
            elif p["kind"] in ("initial", "update", "backfill", "confirmed", "reminder"):
                if row.attempts and row.created_at < start:
                    attempted.add(pair)
                if row.status == "sent" and row.accepted_at < start:
                    reached.add(pair)

    polls = await session.execute(
        select(
            SourceCheck.status,
            SourceCheck.poll_details["pages"].as_integer(),
            SourceCheck.poll_details["cards"].as_integer(),
            SourceCheck.poll_details["elapsed_ms"].as_integer(),
            SourceCheck.poll_details["snapshot_bytes"].as_integer(),
        ).where(SourceCheck.started_at.between(since, now))
    )
    for status, pages, cards, elapsed, size in polls:
        counts["polls"] += 1
        counts["errors"] += status == "error"
        counts["pages"] += pages or 0
        counts["cards"] += cards or 0
        counts["ms"] += elapsed or 0
        counts["bytes"] += size or 0

    publications = await session.execute(
        select(Outage.created_at, Outage.published_at).where(Outage.created_at.between(since, now))
    )
    for observed, published in publications:
        if published is None:
            counts["undated"] += 1
        else:
            counts["dated"] += 1
            counts["lag"] += (observed - published).total_seconds() / 60
    segments = await session.execute(
        select(OutageSegment.event_date, OutageSegment.starts_at, OutageSegment.created_at).where(
            OutageSegment.created_at.between(since, now)
        )
    )
    late = sum(observed >= datetime.combine(day, start, now.tzinfo) for day, start, observed in segments)

    def average(total, number):
        return f"{counts[total] / counts[number]:.1f}" if counts[number] else "—"

    hits = len(eligible & reached)
    coverage = f"{hits}/{len(eligible)} ({hits / len(eligible):.1%})" if eligible else "нет данных"
    return (
        "Уведомления за 30 дней\n"
        f"Охват до начала работ (подписчик × интервал) — {coverage}\n"
        f"Пропущено {len(eligible - reached)}, без попытки до старта {len(eligible - attempted)}\n"
        f"Запросов Telegram {counts['requests']}, принято {counts['sent']}\n"
        f"С напоминаниями {counts['reminders']}, с графиком при подписке {counts['backfills']}\n"
        f"Запретов {counts['forbidden']}, исход неизвестен {counts['unknown']}, ошибок {counts['failed']}\n"
        f"Средняя задержка от срока до приёма, с — днём {average('day_delay', 'day')}, "
        f"ночью {average('night_delay', 'night')}\n"
        f"Опросов {counts['polls']}, ошибок {counts['errors']}, страниц {counts['pages']}, карточек {counts['cards']}\n"
        f"В среднем {average('ms', 'polls')} мс за опрос, снимки {counts['bytes'] / 1048576:.1f} МиБ\n"
        f"От публикации до обнаружения в среднем {average('lag', 'dated')} мин, без метки {counts['undated']}\n"
        f"Сегментов, обнаруженных после начала, {late}. Полностью пропущенные публикации не видны."
    )
