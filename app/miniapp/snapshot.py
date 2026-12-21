from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app.domain import ParsedEvent
from app.miniapp.streets import with_notice_streets
from app.services.schedule import plan_key
from app.sources.district_coverage import district_coverage, fold_district_text, full_city_district_id
from app.sources.links import validated_source_url
from app.subscriptions.catalog import segment_zone_options, zone_selection_key

STREET_VERSION = 3


def snapshot_day(snapshot: dict, day: date, now: datetime) -> tuple[list[dict], bool]:
    """Unfinished intervals and completeness for a day in the verified calendar."""
    selected = day.isoformat()
    if not snapshot["from"] <= selected <= snapshot["through"]:
        return [], False
    rows = snapshot["days"].get(selected, [])
    complete = rows is not None and selected not in snapshot.get("incompleteDays", [])
    cutoff = (now.date().isoformat(), now.strftime("%H:%M"))
    current = [
        row for row in rows or []
        if not row.get("endsAt") or (row.get("endDate", selected), row["endsAt"]) > cutoff
    ]
    return snapshot_rows(current, snapshot.get("streetVersion")), complete


def snapshot_districts(row: dict) -> dict:
    if "partialDistrictIds" in row:
        return row
    # Old snapshots omit the preamble. Keep only coverage already confirmed at sync.
    recovered = district_coverage(row["title"], preamble=None)
    full = list(row.get("fullDistrictIds", []))
    if row.get("zoneId") and row["zoneId"] not in full:
        full.append(row["zoneId"])
    return {
        **row, **recovered,
        "districtIds": list(dict.fromkeys([*row.get("districtIds", []), *recovered["districtIds"], *full])),
        "fullDistrictIds": full,
        "partialDistrictIds": [item for item in recovered["partialDistrictIds"] if item not in full],
    }


def snapshot_rows(rows: list[dict], street_version: int | None) -> list[dict]:
    if street_version == STREET_VERSION:
        return rows
    result = []
    for row in rows:
        # Old snapshots can hold both incomplete geometry and stale subscription options.
        refreshed = snapshot_districts(row).copy()
        refreshed.pop("streets", None)
        refreshed = with_notice_streets(refreshed)
        # Version 2 already has current subscription keys. Only the map changed in version 3.
        if (street_version or 0) < 2 and ("streets" in row or "streets" in refreshed):
            refreshed.pop("subscriptionZones", None)
        result.append(refreshed)
    return result


def build_map_snapshot(events: list[ParsedEvent], start: date, end: date) -> dict:
    days: dict[str, list[dict]] = {}
    incomplete_days: set[str] = set()
    seen = set()
    for event in events:
        if event.last_event_date and event.last_event_date != event.event_date:
            # A range on a calendar entry does not assign individual intervals to dates.
            first = max(start, event.event_date)
            last = min(end, max(event.event_date, event.last_event_date))
            for offset in range((last - first).days + 1):
                incomplete_days.add((first + timedelta(days=offset)).isoformat())
            continue
        day = event.event_date.isoformat()
        if not start <= event.event_date <= end:
            continue
        if not event.schedule_complete:
            incomplete_days.add(day)
            continue
        for segment, row in zip(event.segments, _event_rows(event), strict=True):
            key = plan_key(segment)
            if key in seen:
                continue
            seen.add(key)
            days.setdefault(day, []).append(row)
            if segment.ends_at is not None and segment.ends_at < segment.starts_at:
                tomorrow = event.event_date + timedelta(days=1)
                row.update(startDate=day, endDate=tomorrow.isoformat())
                if tomorrow <= end and segment.ends_at != time.min:
                    days.setdefault(tomorrow.isoformat(), []).append(row)
    for rows in days.values():
        rows.sort(key=lambda row: (row["startsAt"], row["endsAt"] or "", row["title"], row["id"]))
    return {
        "scope": "all-territories",
        "streetVersion": STREET_VERSION,
        "from": start.isoformat(),
        "through": end.isoformat(),
        "days": days,
        "incompleteDays": sorted(incomplete_days),
    }


def _event_rows(event: ParsedEvent) -> list[dict]:
    introduction = fold_district_text(event.schedule_preamble)
    rows = []
    for segment in event.segments:
        title = segment.raw_zone
        locations = segment.location_data or {}
        coverage = locations.get("coverage") or district_coverage(title, preamble=introduction)
        zone_id = full_city_district_id(title) if coverage["fullDistrictIds"] else None
        rows.append(
            {
                "id": f"{event.external_id}-{segment.segment_hash}",
                "title": title,
                "zoneId": zone_id,
                "subscriptionZones": segment_zone_options(segment),
                "matchKeys": [zone_selection_key(term) for term in locations.get("terms", [])],
                "matchReasons": {zone_selection_key(k): v for k, v in locations.get("reasons", {}).items()},
                "restrictions": locations.get("restrictions", ""),
                **coverage,
                "startsAt": segment.starts_at.isoformat(timespec="minutes"),
                "endsAt": segment.ends_at.isoformat(timespec="minutes") if segment.ends_at else None,
                **({"durationText": segment.duration_text} if segment.duration_text else {}),
                "sourceUrl": validated_source_url(event.url),
            }
        )
    return [with_notice_streets(row) for row in rows]
