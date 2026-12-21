"""Reconcile one complete calendar traversal with the last reliable revisions."""

from collections import defaultdict
from datetime import date, datetime, timedelta

from app.db import repositories as repo
from app.domain import ParsedEvent
from app.services.schedule import interval_bounds, plan_key


def active_copies(outages) -> dict:
    copies = defaultdict(list)
    for outage in outages:
        for segment in outage.segments:
            if segment.status == "active":
                copies[plan_key(segment)].append([segment.id, segment.version])
    return copies


async def publish_schedule(session, events: list[ParsedEvent], snapshot: dict, started: datetime, previous):
    start, end = date.fromisoformat(snapshot["from"]), date.fromisoformat(snapshot["through"])
    saved = await repo.schedule_outages(session, start, end)
    incoming = {event.external_id: event for event in events}
    plans = {plan_key(s) for event in events if event.schedule_complete for s in event.segments}
    incomplete = set(snapshot["incompleteDays"])
    alerts = []
    recheck = []
    expected = 0
    missing = []
    for outage in saved:
        event = incoming.get(outage.external_id)
        if not event and outage.pause_reason == "replaced":
            # A newer ID carried the entire plan. Only track its subsequent revisions.
            continue
        current = [
            s for s in outage.segments if s.status == "active" and interval_bounds(s, started.tzinfo)[1] > started
        ]
        covered = start <= (outage.calendar_start or outage.event_date) <= end
        if current and covered:
            expected += 1
        if event and event.schedule_complete:
            continue
        unresolved = [s for s in current if plan_key(s) not in plans]
        outage.pause_reason = event.problem if event else "missing" if covered else "outside_window"
        if event or not covered or not unresolved:
            outage.missing_since = None
        if not unresolved:
            if current and not event:
                outage.pause_reason = "replaced"
            continue
        for segment in unresolved:
            incomplete.add(segment.event_date.isoformat())
            if segment.ends_at and segment.ends_at < segment.starts_at:
                incomplete.add((segment.event_date + timedelta(days=1)).isoformat())
        if not event and covered:
            missing.append(outage)

    mass = len(missing) >= 2 and 2 * len(missing) >= expected
    comparable = bool(events) and not mass and all(event.schedule_complete for event in events)
    consecutive = previous and previous.status == "success" and comparable
    for outage in missing:
        if not consecutive or not outage.missing_since:
            outage.missing_since = started if comparable else None
        repeated = outage.missing_since and started - outage.missing_since >= timedelta(minutes=10)
        if not outage.alerted_at and (mass or not events or expected == 1 or repeated):
            if repeated and outage.source_url:
                recheck.append((outage.external_id, outage.source_url))
            alerts.append(f"Нет карточки №{outage.external_id}")
            outage.alerted_at = started

    confirmed = {}
    copies = active_copies(saved)
    selected = {}
    cancellations = {
        plan_key(s): s for o in saved for s in o.segments if s.decision and s.decision["kind"] == "cancelled"
    }
    prior_ids = (previous.poll_details or {}).get("ids", {}) if previous else {}
    for event in events:
        if not event.schedule_complete:
            if event.problem == "cancellation" and prior_ids.get(event.external_id, {}).get("quality") != event.problem:
                alerts.append(f"Возможная отмена №{event.external_id}")
            continue
        outage, changed, created = await repo.upsert_outage_event(session, event)
        outage.confirmed_at = started
        outage.missing_since = outage.pause_reason = outage.alerted_at = None
        if not start <= event.event_date <= end:
            continue
        for segment in [*changed, *outage.segments]:
            if segment.status != "active" or plan_key(segment) not in plans:
                continue
            key = plan_key(segment)
            if key in cancellations:
                cancelled = cancellations[key]
                if not cancelled.decision.get("conflict"):
                    alerts.append(f"После отмены вернулась карточка №{event.external_id}")
                    cancelled.decision = {**cancelled.decision, "conflict": True}
                incomplete.add(str(segment.event_date))
                row_id = f"{event.external_id}-{segment.segment_hash}"
                for rows in snapshot["days"].values():
                    rows[:] = [row for row in rows if row["id"] != row_id]
                continue
            if segment.decision:
                segment.decision = None
            pair = [segment.id, segment.version]
            if pair not in copies[key]:
                copies[key].append(pair)
            if key not in selected:
                selected[key] = str(segment.id)
                confirmed[str(segment.id)] = {
                    "version": segment.version,
                    "copies": copies[key],
                    "sources": [],
                    "initial": created or segment.version == 1,
                }
            reference = [event.external_id, outage.current_version, event.url]
            if reference not in confirmed[selected[key]]["sources"]:
                confirmed[selected[key]]["sources"].append(reference)
    snapshot["confirmed"] = confirmed
    snapshot["incompleteDays"] = sorted(incomplete)
    return alerts, recheck
