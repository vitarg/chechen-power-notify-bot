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


def test_mixed_district_coverage_and_long_street_list_survive_storage(notices):
    from app.subscriptions.catalog import zone_selection_key

    afternoon, morning = map(parse_event_payload, notices)
    snapshot = build_map_snapshot([afternoon, morning], DEC_2, DEC_3)
    assert snapshot["days"][str(DEC_2)][0]["partialDistrictIds"] == ["ачхой-мартановский", "серноводский"]
    city, districts = morning.segments
    restored = repo._segment_to_domain(repo._build_segment(1, districts, 1))
    rows = {r["title"]: r for r in snapshot["days"][str(DEC_3)]}
    row = rows[districts.raw_zone]
    assert row["fullDistrictIds"] == ["ножай-юртовский"]
    assert row["partialDistrictIds"] == ["веденский", "гудермесский", "ачхой-мартановский"]
    for district in row["districtIds"]:
        terms = [f"district:{district}", f"district_full:{district}"]
        assert matching_subscription_terms(terms, restored) == (terms if district == "ножай-юртовский" else terms[:1])
    city_row = rows[city.raw_zone]
    assert not any(opt["kind"] == "street" for opt in city_row["subscriptionZones"])
    assert zone_selection_key("street:akhmatovsky:street:попова") in city_row["matchKeys"]


@pytest.mark.parametrize("before", [True, False])
def test_exclusion_blocks_full_and_street_expansion_before_or_inside_interval(before):
    restriction = "За исключением ул. Попова"
    line = "с 09:00 до 16:00 Весь Ахматовский район"
    raw = f"<div>{restriction}</div><p>{line}</p>" if before else f"<p>{line}<br>{restriction}</p>"
    event = parse_event_payload({"id": 1, "start_date": str(DEC_3), "description": raw})
    [row] = build_map_snapshot([event], DEC_3, DEC_3)["days"][str(DEC_3)]
    assert row["restrictions"] == restriction
    assert row["fullDistrictIds"] == [] and row["zoneId"] is None
    restored = repo._segment_to_domain(repo._build_segment(1, event.segments[0], 1))
    terms = ["district:akhmatovsky", "district_full:akhmatovsky", "street:akhmatovsky:street:попова"]
    assert matching_subscription_terms(terms, restored) == terms[:1]


async def test_same_segment_hash_recalculates_recipient_after_parser_correction():
    raw = {"id": 1, "start_date": str(DEC_3), "description": "с 09:00 до 16:00 Веденский район: с. Белгатой"}
    first = parse_event_payload(raw)
    revised = parse_event_payload({**raw, "description": raw["description"].replace("район:", "район,")})
    segment = repo._build_segment(1, first.segments[0], 1)
    segment.status = "active"
    assert segment.segment_hash == revised.segments[0].segment_hash
    segment.location_data = None  # Existing DB record from before the migration.
    saved = Outage(id=1, content_hash=first.content_hash, current_version=1, segments=[segment])
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = saved
    _, changed, _ = await repo.upsert_outage_event(session, revised)
    assert changed == [segment] and segment.version == 1
    terms = ["place:веденский:белгатой", "place:шалинский:белгатой", "белгатой"]
    assert matching_subscription_terms(terms, repo._segment_to_domain(segment)) == terms[:1]


def test_calendar_end_alone_changes_revision_and_invalid_utc_uses_local_offset(notices):
    from datetime import UTC, datetime

    raw = {**notices[1], "date_utc": "?", "date": "2026-12-02T15:17:00+03:00", "modified_utc": "2026-12-02 13:30:00"}
    notice = parse_event_payload(raw)
    assert notice.published_at == datetime(2026, 12, 2, 12, 17, tzinfo=UTC)
    assert notice.modified_at == datetime(2026, 12, 2, 13, 30, tzinfo=UTC)
    changed = parse_event_payload({**raw, "end_date": "2026-12-02 19:00:00"})
    assert changed.content_hash != notice.content_hash
    assert changed.segments == notice.segments
