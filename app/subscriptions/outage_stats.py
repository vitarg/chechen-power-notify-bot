from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OutageSegment
from app.domain import ParsedOutageSegment
from app.sources.chechenenergo import is_valid_landmark
from app.sources.district_coverage import district_coverage
from app.sources.notice_streets import parse_notice_streets
from app.subscriptions.catalog import _is_covered_by_reference_settlement, zone_selection_key
from app.subscriptions.places import match_notice_places
from app.subscriptions.reference import reference_registry, street_name_key, street_term
from app.subscriptions.zones import normalize_zone_term

_DURATION_HOURS_RE = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass
class _PlaceAccumulator:
    normalized_name: str
    display_name: str
    subtitle: str | None = None
    outages: int = 0
    full_outages: int = 0
    total_minutes: int = 0
    dates: set[date] = field(default_factory=set)
    last_event_date: date | None = None

    def record(self, event_date: date, minutes: int, *, full: bool = False) -> None:
        self.outages += 1
        if full:
            self.full_outages += 1
        self.total_minutes += minutes
        self.dates.add(event_date)
        if self.last_event_date is None or event_date > self.last_event_date:
            self.last_event_date = event_date

    def to_dict(self, *, include_full: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "key": zone_selection_key(self.normalized_name),
            "normalizedName": self.normalized_name,
            "name": self.display_name,
            "outages": self.outages,
            "daysCount": len(self.dates),
            "totalMinutes": self.total_minutes,
            "totalHours": round(self.total_minutes / 60, 1),
            "lastEventDate": self.last_event_date.isoformat() if self.last_event_date else None,
        }
        if self.subtitle:
            payload["subtitle"] = self.subtitle
        if include_full:
            payload["fullOutages"] = self.full_outages
        return payload


def segment_duration_minutes(segment: ParsedOutageSegment | OutageSegment) -> int:
    """Оценивает длительность сегмента отключения в минутах."""
    if segment.ends_at is not None:
        start_min = segment.starts_at.hour * 60 + segment.starts_at.minute
        end_min = segment.ends_at.hour * 60 + segment.ends_at.minute
        return end_min - start_min if end_min >= start_min else (24 * 60 - start_min) + end_min
    if segment.duration_text:
        numbers = [float(token.replace(",", ".")) for token in _DURATION_HOURS_RE.findall(segment.duration_text)]
        if numbers:
            avg_hours = sum(numbers) / len(numbers)
            return round(avg_hours * 60)
    return 0


def compute_top_outage_places(
    segments: Iterable[ParsedOutageSegment | OutageSegment],
    *,
    days: int | None = 30,
    limit: int = 15,
) -> dict[str, Any]:
    """Строит рейтинг самых часто отключаемых районов, населённых пунктов и улиц Грозного."""
    registry = reference_registry()
    districts_acc: dict[str, _PlaceAccumulator] = {}
    settlements_acc: dict[str, _PlaceAccumulator] = {}
    streets_acc: dict[str, _PlaceAccumulator] = {}

    total_segments = 0
    all_dates: set[date] = set()

    for segment in segments:
        total_segments += 1
        event_date = segment.event_date
        all_dates.add(event_date)
        minutes = segment_duration_minutes(segment)

        # 1. Districts
        coverage = district_coverage(segment.raw_zone)
        full_set = set(coverage["fullDistrictIds"])
        for district_id in coverage["districtIds"]:
            district = registry.districts_by_id.get(district_id)
            if district is None:
                continue
            acc = districts_acc.get(district.normalized_name)
            if acc is None:
                acc = _PlaceAccumulator(
                    normalized_name=district.normalized_name,
                    display_name=district.display_name,
                    subtitle=district.subtitle,
                )
                districts_acc[district.normalized_name] = acc
            acc.record(event_date, minutes, full=district_id in full_set)

        # 2. Settlements + Chechenenergo-specific suburbs
        seen_settlements: set[str] = set()
        for place in match_notice_places(segment.raw_zone):
            if place.normalized_name in seen_settlements:
                continue
            seen_settlements.add(place.normalized_name)
            acc = settlements_acc.get(place.normalized_name)
            if acc is None:
                acc = _PlaceAccumulator(
                    normalized_name=place.normalized_name,
                    display_name=place.display_name,
                    subtitle=place.subtitle,
                )
                settlements_acc[place.normalized_name] = acc
            acc.record(event_date, minutes)

        for value in (segment.locality, *(segment.landmarks or ())):
            term = normalize_zone_term(value)
            if term is None or term in seen_settlements:
                continue
            if _is_covered_by_reference_settlement(term, registry.unambiguous_settlement_terms):
                continue
            if not is_valid_landmark(value or "", term):
                continue
            seen_settlements.add(term)
            acc = settlements_acc.get(term)
            if acc is None:
                acc = _PlaceAccumulator(
                    normalized_name=term,
                    display_name=value.strip() if value else term,
                )
                settlements_acc[term] = acc
            acc.record(event_date, minutes)

        # 3. Grozny streets
        seen_streets: set[str] = set()
        for street in parse_notice_streets(segment.raw_zone, include_aliases=True):
            kind = street["kind"]
            district_id = street["districtId"]
            for raw_name in (street["name"], *street.get("aliases", ())):
                bare_name = street_name_key(raw_name)
                if not bare_name:
                    continue
                if district_id:
                    record = registry.streets_by_term.get(street_term(district_id, kind, bare_name))
                    matched_records = (record,) if record else ()
                else:
                    records = registry.streets_by_kind_and_name.get((kind, bare_name), ())
                    matched_records = records if len(records) == 1 else ()
                for record in matched_records:
                    if record.normalized_name in seen_streets:
                        continue
                    seen_streets.add(record.normalized_name)
                    acc = streets_acc.get(record.normalized_name)
                    if acc is None:
                        acc = _PlaceAccumulator(
                            normalized_name=record.normalized_name,
                            display_name=record.display_name,
                            subtitle=record.subtitle,
                        )
                        streets_acc[record.normalized_name] = acc
                    acc.record(event_date, minutes)

    def _rank(bucket: dict[str, _PlaceAccumulator], *, include_full: bool = False) -> list[dict[str, Any]]:
        ordered = sorted(
            bucket.values(),
            key=lambda item: (-item.outages, -item.total_minutes, item.display_name.casefold()),
        )
        return [item.to_dict(include_full=include_full) for item in ordered[:limit]]

    period = f"{days}d" if days is not None else "all"
    return {
        "period": period,
        "days": days,
        "totalSegments": total_segments,
        "totalOutageDays": len(all_dates),
        "districts": _rank(districts_acc, include_full=True),
        "settlements": _rank(settlements_acc),
        "streets": _rank(streets_acc),
    }


def parse_stats_period(raw: str | None) -> int | None:
    if raw is None or raw == "" or raw == "30" or raw == "30d":
        return 30
    if raw in {"90", "90d"}:
        return 90
    if raw in {"all", "0"}:
        return None
    raise ValueError("invalid_period")


async def get_top_outage_places(
    session: AsyncSession,
    *,
    today: date,
    days: int | None = 30,
    limit: int = 15,
) -> dict[str, Any]:
    statement = select(OutageSegment).where(OutageSegment.status == "active")
    if days is not None:
        cutoff = today - timedelta(days=days - 1)
        statement = statement.where(OutageSegment.event_date >= cutoff, OutageSegment.event_date <= today)
    segments = list(await session.scalars(statement))
    return compute_top_outage_places(segments, days=days, limit=limit)
