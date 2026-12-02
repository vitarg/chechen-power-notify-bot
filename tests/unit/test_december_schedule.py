import json
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repositories as repo
from app.db.models import Outage, OutageSegment
from app.miniapp.snapshot import build_map_snapshot
from app.sources.chechenenergo import parse_event_payload
from app.subscriptions.zones import matching_subscription_terms

DEC_2 = date(2026, 12, 2)
DEC_3 = date(2026, 12, 3)


@pytest.fixture
def notices():
    fixture = Path(__file__).parents[1] / "fixtures" / "december_2_3_events.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


def test_two_notices_on_one_calendar_day(notices):
    second, third = map(parse_event_payload, notices)
    assert second.event_date == second.last_event_date == DEC_2
    assert third.event_date == third.last_event_date == DEC_3
    snapshot = build_map_snapshot([second, third], DEC_2, DEC_3)
    assert snapshot["incompleteDays"] == []
    [afternoon] = snapshot["days"][str(DEC_2)]
    assert (afternoon["startsAt"], afternoon["endsAt"], afternoon["durationText"]) == ("15:30", None, "1,5–2 часа")
    morning = snapshot["days"][str(DEC_3)]
    assert [(row["startsAt"], row["endsAt"]) for row in morning] == [("09:00", "16:00")] * 2
    assert any("Арбатская" in row["title"] for row in morning)
    city_row = next(row for row in morning if "Фасадная" in row["title"])
    by_name = {s["name"]: s for s in city_row["streets"]}
    assert by_name["Попова"]["geometry"]["type"] == "MultiLineString"
    assert by_name["Фасадная"]["districtId"] == "akhmatovsky"
    assert "geometry" not in by_name["Фасадная"]
    assert by_name["Библиотечная"]["restricted"] and "geometry" not in by_name["Библиотечная"]
    assert all("streets" not in row for row in morning if row is not city_row)
    city, districts = third.segments
    terms = ["новые алды", "арбатская", "моздокская"]
    assert matching_subscription_terms(terms, city) == ["новые алды"]
    assert matching_subscription_terms(terms, districts) == []


@pytest.mark.parametrize("title", ["Ограничения 2–3.12.2026", "Ограничения 31.11.2026", "Перенос с 03.12.2026"])
def test_ambiguous_or_invalid_title_keeps_calendar_day(notices, title):
    event = parse_event_payload({**notices[1], "title": title})
    assert event.event_date == event.last_event_date == DEC_2


def test_single_date_title_cannot_override_a_multiday_calendar_entry(notices):
    event = parse_event_payload({**notices[1], "end_date": "2026-12-04 00:00:00"})
    assert (event.event_date, event.last_event_date) == (DEC_2, DEC_3)
    assert event.segments == []
    assert build_map_snapshot([event], DEC_2, DEC_3)["incompleteDays"] == [str(DEC_2), str(DEC_3)]


async def test_saved_intervals_are_replaced_once_and_can_be_reinstated(notices):
    old = parse_event_payload({**notices[1], "title": "Ограничения 2.12.2026"})
    corrected = parse_event_payload(notices[1])
    saved = Outage(
        id=1, event_date=old.event_date, content_hash=old.content_hash, current_version=1,
        segments=[OutageSegment(**vars(s), status="active", version=1) for s in old.segments],
    )
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = saved
    _, updates, _ = await repo.upsert_outage_event(session, corrected)
    assert [s.status for s in saved.segments] == ["superseded"] * 2
    assert saved.event_date == DEC_3 and [s.event_date for s in updates] == [DEC_3] * 2
    for segment in updates:
        segment.status = "active"
    saved.segments.extend(updates)
    _, updates, _ = await repo.upsert_outage_event(session, corrected)
    assert updates == []
    _, restored, _ = await repo.upsert_outage_event(session, old)
    assert len(restored) == 2
    assert all(s.event_date == DEC_2 and s.status == "active" and s.version == 3 for s in restored)
