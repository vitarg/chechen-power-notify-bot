from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from xml.etree import ElementTree

import pytest
from aiogram.enums import ChatType
from aiogram.filters import CommandObject
from aiogram.types import MenuButtonCommands, MenuButtonWebApp, WebAppInfo
from aiohttp.test_utils import TestClient, TestServer
from bs4 import BeautifulSoup
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.bot.commands import ADMIN_COMMANDS, USER_COMMANDS, setup_bot_commands
from app.bot.handlers import open_zones, start
from app.config import Settings
from app.db.models import Outage, OutageSegment, SourceCheck, User
from app.miniapp import web
from app.miniapp.snapshot import build_map_snapshot
from app.sources.chechenenergo import parse_event_payload
from app.subscriptions.catalog import zone_selection_key

DAY = date(2026, 11, 30)
NOW = datetime(2026, 11, 30, 0, 10, tzinfo=web.MOSCOW)
URL = "https://power.example.org/miniapp/"
ROOT_URL = "https://net-sveta.ru/"
SOURCE = "https://chechenenergo.ru/event/outages/"


def event(description, *, event_id=1, title="Плановые отключения", url=SOURCE):
    return parse_event_payload(
        {"id": event_id, "start_date": str(DAY), "title": title, "url": url, "description": description}
    )


def test_snapshot_preserves_qualified_areas_and_updated_intervals():
    full = "Весь Шейх-Мансуровский район г. Грозного"
    partial = "Часть г.Грозного: ул. Мира (частично)"
    release = event(f"<p>с 14:00 до 16:00 — {full}</p><p>с 08:30 до 10:15 — {partial}</p>")
    old = build_map_snapshot([release], DAY, DAY)["days"][str(DAY)]
    assert [(r["title"], r["zoneId"], r["startsAt"], r["endsAt"]) for r in old] == [
        (partial, None, "08:30", "10:15"),
        (full, "sheikh-mansurovsky", "14:00", "16:00"),
    ]
    assert all(row["sourceUrl"] == SOURCE for row in old)
    revised = build_map_snapshot([event(f"с 08:30 до 10:15 — {partial}")], DAY, DAY)["days"][str(DAY)]
    assert revised == old[:1]
    assert build_map_snapshot([], DAY, DAY)["days"] == {}


@pytest.mark.parametrize(
    "zone",
    [
        "Шейх-Мансуровский район",
        "Часть Шейх-Мансуровского района",
        "Шейх–Мансуровский район: ул. Шатойская",
        "Весь Шейх-Мансуровский район, кроме ул. Мира",
        "Ахматовский район: ул. Шатойская",
        "Часть Путинского района",
        "В Путинском районе: ул. Мира",
    ],
)
def test_text_only_grozny_notices_keep_the_source_scope(zone):
    result = build_map_snapshot([event(f"с 08:00 до 09:00 — {zone}")], DAY, DAY)["days"][str(DAY)]
    assert len(result) == 1
    assert result[0]["title"] == zone
    assert result[0]["zoneId"] is None


@pytest.mark.parametrize(
    "stem,zone_id",
    [
        ("Ахматовск", "akhmatovsky"),
        ("Байсангуровск", "baysangurovsky"),
        ("Висаитовск", "visaitovsky"),
        ("Путинск", "putinsky"),
        ("Шейх-Мансуровск", "sheikh-mansurovsky"),
    ],
)
def test_all_city_polygons_require_explicitly_complete_coverage(stem, zone_id):
    district = f"{stem}ий район"
    notices = [
        (f"Весь {district}", zone_id),
        (f"{district} г. Грозного (целиком)", zone_id),
        (f"На всей территории {stem}ого района", zone_id),
        (district, None),
        (f"Часть {stem}ого района", None),
        (f"{district}: ул. Мира", None),
        (f"{district} полностью, кроме ул. Мира", None),
    ]
    release = event("".join(f"<p>с {hour:02}:00 до 18:00 — {title}</p>" for hour, (title, _) in enumerate(notices, 8)))
    snapshot = build_map_snapshot([release], DAY, DAY)
    rows = snapshot["days"][str(DAY)]
    assert [(r["title"], r["zoneId"]) for r in rows] == notices
    assert all(row["districtIds"] == [zone_id] for row in rows)
    assert [row["fullDistrictIds"] for row in rows] == [[zone_id]] * 3 + [[]] * 4
    assert [row["partialDistrictIds"] for row in rows] == [[]] * 4 + [[zone_id]] * 3
    assert snapshot["incompleteDays"] == []


def test_qualifier_on_separate_line_is_retained_without_coloring_the_district():
    source = event("<p>с 08:00 до 09:00 — весь Шейх-Мансуровский район</p><p>кроме ул. Мира</p>")
    row = build_map_snapshot([source], DAY, DAY)["days"][str(DAY)][0]
    assert row["zoneId"] is None
    assert "кроме ул. Мира" in row["title"]


def test_other_areas_and_street_named_after_ivan_are_listed_without_city_polygons():
    other = event(
        "<p>с 08:00 до 09:00 — Грозненский район: с. Побединское</p>"
        "<p>с 10:00 до 12:00 — г. Гудермес, улица Ивана Грозного</p>"
    )
    snapshot = build_map_snapshot([other], DAY, DAY)
    assert [(r["title"], r["zoneId"]) for r in snapshot["days"][str(DAY)]] == [
        ("Грозненский район: с. Побединское", None),
        ("г. Гудермес, улица Ивана Грозного", None),
    ]
    assert snapshot["incompleteDays"] == []


def test_shelkovskoy_and_shared_plural_district_heading_confirm_other_areas():
    outside = (
        "<p>с 08:00 до 10:00 Шелковской район: ст. Червлённая, частично г. Шелковская</p>"
        "<p>с 10:00 до 13:00 Ножай-Юртовский и Веденский районы: с. Зандак</p>"
        "<p>с 11:00 до 15:00 Наурский район: ст. Наурская</p>"
    )
    urban = "Часть г. Грозного: ул. Мира"
    snapshot = build_map_snapshot([event(outside + f"<p>с 12:00 до 14:00 {urban}</p>")], DAY, DAY)
    assert [row["title"] for row in snapshot["days"][str(DAY)]] == [
        "Шелковской район: ст. Червлённая, частично г. Шелковская",
        "Ножай-Юртовский и Веденский районы: с. Зандак",
        "Наурский район: ст. Наурская",
        urban,
    ]
    assert [row["districtIds"] for row in snapshot["days"][str(DAY)]] == [
        ["шелковской"], ["ножай-юртовский", "веденский"], ["наурский"], [],
    ]
    assert all(row["fullDistrictIds"] == [] for row in snapshot["days"][str(DAY)])
    assert snapshot["incompleteDays"] == []


@pytest.mark.parametrize(
    "district",
    [
        "Ачхой-Мартановский", "Веденский", "Грозненский", "Гудермесский", "Итум-Калинский",
        "Курчалоевский", "Надтеречный", "Наурский", "Ножай-Юртовский", "Серноводский",
        "Урус-Мартановский", "Шалинский", "Шаройский", "Шатойский", "Шелковской",
    ],
)
def test_only_an_explicitly_full_municipal_district_is_marked_as_fully_affected(district):
    release = event(
        f"<p>с 08:00 до 11:00 Весь {district} район</p>"
        f"<p>с 12:00 до 15:00 {district} район</p>"
        f"<p>с 16:00 до 18:00 {district} район: ул. Мира</p>"
    )
    rows = build_map_snapshot([release], DAY, DAY)["days"][str(DAY)]
    district_id = district.lower()
    assert [row["districtIds"] for row in rows] == [[district_id], [district_id], [district_id]]
    assert [row["fullDistrictIds"] for row in rows] == [[district_id], [], []]
    assert [row["partialDistrictIds"] for row in rows] == [[], [], [district_id]]
    assert all(row["zoneId"] is None for row in rows)


@pytest.mark.parametrize(
    "zone,mentioned,whole",
    [
        ("На всей территории Шёлковского района", ["шелковской"], ["шелковской"]),
        ("В Шёлковском муниципальном районе: ст. Червлённая", ["шелковской"], []),
        ("Полностью Наурский и Веденский районы", ["наурский", "веденский"], ["наурский", "веденский"]),
        (
            "Ножай — Юртовский, Итум Калинский, частично Шатойский районы",
            ["ножай-юртовский", "итум-калинский", "шатойский"], [],
        ),
        ("Весь Веденский район; Шалинский район: с. Автуры", ["веденский", "шалинский"], ["веденский"]),
        ("Весь Наурский район, кроме ст. Наурская", ["наурский"], []),
        ("Весь Наурский район; кроме Шелковского района", ["наурский"], []),
        ("Грозный: ул. Наурская и Гудермесская", [], []),
        ("Часть г. Аргуна, район рынка", [], []),
    ],
)
def test_district_ids_follow_named_areas_and_their_qualifications(zone, mentioned, whole):
    row = build_map_snapshot([event(f"с 08:00 до 12:00 {zone}")], DAY, DAY)["days"][str(DAY)][0]
    assert (row["title"], row["districtIds"], row["fullDistrictIds"]) == (zone, mentioned, whole)


def test_restriction_before_the_interval_suppresses_a_district_wide_polygon():
    release = event("<p>За исключением ул. Мира</p><p>с 08:00 до 12:00 Весь Наурский район</p>")
    row = build_map_snapshot([release], DAY, DAY)["days"][str(DAY)][0]
    assert row["districtIds"] == ["наурский"] and row["fullDistrictIds"] == []
    assert row["partialDistrictIds"] == ["наурский"]


@pytest.mark.parametrize(("title", "partial"), [
    ("Ножай-Юртовский, Итум-Калинский, частично Шатойский районы", ["шатойский"]),
    ("Весь Веденский район; Путинский район г. Грозного: ул. Мира", ["putinsky"]),
    ("Весь Веденский район, частично Шалинский район", ["шалинский"]),
    ("Весь Веденский район; кроме с. Ведено", ["веденский"]),
    ("Весь Наурский район; ул. Мира, ул. Школьная", ["наурский"]),
    ("Ахматовский район г. Грозного (частично)", ["akhmatovsky"]),
    ("Частичное отключение электроэнергии в Наурском районе", ["наурский"]),
    ("Гудермесский район; г. Грозный: ул. Мира", []),
])
def test_partial_coverage_applies_only_to_the_qualified_district(title, partial):
    row = build_map_snapshot([event(f"с 08:00 до 12:00 {title}")], DAY, DAY)["days"][str(DAY)][0]
    assert row["partialDistrictIds"] == partial


def test_explicit_partial_announcement_preamble_applies_to_the_district_heading():
    source = event("<p>Частичное отключение электроэнергии:</p><p>с 08:00 до 10:00 Путинский район</p>")
    row = build_map_snapshot([source], DAY, DAY)["days"][str(DAY)][0]
    assert row["partialDistrictIds"] == ["putinsky"]
    assert row["fullDistrictIds"] == [] and row["zoneId"] is None


def test_separate_district_headings_keep_their_own_qualifiers_and_exclusions():
    title = "Весь Веденский район, частично Шалинский район, кроме с. Герменчук"
    row = build_map_snapshot([event(f"с 08:00 до 12:00 {title}")], DAY, DAY)["days"][str(DAY)][0]
    assert row["fullDistrictIds"] == ["веденский"]
    assert row["partialDistrictIds"] == ["шалинский"]


@pytest.mark.parametrize(
    "zone",
    [
        "Ножай-Юртовский и Веденский районы, Грозный: с. Зандак",
        "Веденский район и г. Грозный: с. Дышне-Ведено, ул. Мира",
        "г. Грозный, Шали и Аргун: ул. Мира",
        "Наурский район: ст. Наурская; г. Грозный",
        "Шелковской район: ст. Червлённая; улицы Грозного: Мира, Сунженская",
        "Наурский район: ст. Наурская, г. Грозный: ул. Мира",
    ],
)
def test_mixed_source_groups_keep_the_entire_original_territory(zone):
    snapshot = build_map_snapshot([event(f"с 08:00 до 11:00 {zone}")], DAY, DAY)
    assert [(r["title"], r["zoneId"]) for r in snapshot["days"][str(DAY)]] == [(zone, None)]
    assert snapshot["incompleteDays"] == []


@pytest.mark.parametrize(
    "body",
    [
        "",
        "Отключения в г. Грозном, время уточняется",
        "с 09:00 до 12:00",
    ],
)
def test_empty_or_incomplete_notice_is_not_a_confirmed_empty_day(body):
    snapshot = build_map_snapshot([event(body)], DAY, DAY)
    assert snapshot["days"] == {}
    assert snapshot["incompleteDays"] == [str(DAY)]


def test_external_link_from_event_is_only_published_for_the_source():
    source = event("с 08:00 до 09:00 — г. Грозный: ул. Мира", url="https://example.org/link")
    row = build_map_snapshot([source], DAY, DAY)["days"][str(DAY)][0]
    assert row["sourceUrl"] is None


def test_unrecognized_time_holds_the_unverified_revision():
    source = event("<p>с 09:00 до 12:00 — г. Гудермес</p><p>Часть г. Грозного — 13:00–15:00</p>")
    snapshot = build_map_snapshot([source], DAY, DAY)
    assert snapshot["incompleteDays"] == [str(DAY)]
    assert snapshot["days"] == {}


def test_each_territory_heading_before_its_time_stays_with_its_own_streets():
    source = event("<p>Аргун: с 09:00 до 12:00 — ул. Мира</p><p>Грозный: с 13:00 до 15:00 — ул. Кирова</p>")
    rows = build_map_snapshot([source], DAY, DAY)["days"][str(DAY)]
    assert [(r["startsAt"], r["title"]) for r in rows] == [
        ("09:00", "Аргун: ул. Мира"), ("13:00", "Грозный: ул. Кирова"),
    ]


def test_multiday_calendar_entry_does_not_assign_a_time_to_unverified_dates():
    entry = {
        "id": 1, "start_date": str(DAY), "end_date": "2026-12-03 00:00:00",
        "description": "с 10:00 до 12:00 Весь Шейх-Мансуровский район",
    }
    end = date(2026, 12, 4)
    ranged = build_map_snapshot([parse_event_payload(entry)], DAY, end)
    assert ranged["incompleteDays"] == ["2026-11-30", "2026-12-01", "2026-12-02"]
    assert ranged["days"] == {}
    entry["end_date"] = "2026-12-01 00:00:00"
    single = build_map_snapshot([parse_event_payload(entry)], DAY, end)
    assert single["incompleteDays"] == []
    assert single["days"][str(DAY)][0]["zoneId"] == "sheikh-mansurovsky"


@pytest.fixture
def session():
    session = AsyncMock()
    session.__aenter__.return_value = session
    return session


@pytest.fixture
async def client(monkeypatch, session, tmp_path):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(web, "datetime", Clock)
    async with TestClient(TestServer(web.create_app(lambda: session, dist=tmp_path))) as client:
        yield client


@pytest.mark.parametrize(
    "query",
    ["", "date=", "date=20261130", "date=2026-02-31", "date=a&date=b", "date=2026-11-29", "date=2026-12-31"],
)
async def test_invalid_dates_are_rejected_before_reading_the_database(client, session, query):
    response = await client.get(f"/miniapp/api/outages?{query}")
    assert response.status == 400
    assert await response.json() == {"error": "invalid_date"}
    session.scalar.assert_not_awaited()


async def test_checked_weekend_snapshot_and_inclusive_moscow_horizon(client, session):
    friday = datetime(2026, 11, 27, 18, 0, tzinfo=web.MOSCOW)
    short_end = DAY + timedelta(days=2)
    snapshot = build_map_snapshot([event("с 09.00 до 12.15 г. Грозный: ул. Мира")], DAY, short_end)
    session.scalar.return_value = SourceCheck(status="success", checked_at=friday, map_snapshot=snapshot)
    assert (await client.get(f"/miniapp/api/outages?date={DAY}")).status == 503
    sunday = datetime(2026, 11, 29, 21, 50, tzinfo=web.MOSCOW)
    session.scalar.return_value = SourceCheck(status="success", checked_at=sunday, map_snapshot=snapshot)
    assert (await client.get(f"/miniapp/api/outages?date={DAY}")).status == 503
    midnight = NOW.replace(minute=0)
    session.scalar.return_value = SourceCheck(status="success", checked_at=midnight, map_snapshot=snapshot)
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert await response.json() == {
        "date": str(DAY),
        "outages": snapshot["days"][str(DAY)],
        "updatedAt": midnight.isoformat(),
        "nextCheckAt": "2026-11-30T00:30:00+03:00",
        "availableThrough": str(short_end),
        "complete": True,
    }
    confirmed = await client.get(f"/miniapp/api/outages?date={short_end}")
    assert (await confirmed.json())["outages"] == []
    assert (await client.get("/miniapp/api/outages?date=2026-12-03")).status == 503
    snapshot["through"] = "2027-01-01"
    last = await client.get("/miniapp/api/outages?date=2026-12-30")
    assert (await last.json())["availableThrough"] == "2026-12-30"


async def test_old_region_wide_snapshot_recovers_mentions_without_assuming_whole_coverage(client, session):
    row = {
        "id": "legacy", "title": "Весь Шёлковский район", "zoneId": None,
        "startsAt": "09:00", "endsAt": "12:00", "sourceUrl": SOURCE,
    }
    snapshot = {"scope": "all-territories", "from": str(DAY), "through": str(DAY), "days": {str(DAY): [row]}}
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    assert response.status == 200
    assert (await response.json())["outages"] == [
        {**row, "districtIds": ["шелковской"], "fullDistrictIds": [], "partialDistrictIds": [], "subscriptionZones": []}
    ]
    assert "districtIds" not in row


async def test_street_map_works_with_snapshot_saved_before_street_matching(client, session):
    row = {
        "id": "existing", "title": "Часть г. Грозного: Ахматовский район: улицы: Попова, Фасадная",
        "startsAt": "09:00", "endsAt": "16:00", "partialDistrictIds": ["akhmatovsky"], "subscriptionZones": [],
    }
    snapshot = {"scope": "all-territories", "from": str(DAY), "through": str(DAY), "days": {str(DAY): [row]}}
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    assert response.status == 200
    [item] = (await response.json())["outages"]
    popova, fasadnaya = item["streets"]
    assert popova["name"] == "Попова" and popova["geometry"]["type"] == "MultiLineString"
    assert fasadnaya["name"] == "Фасадная" and "geometry" not in fasadnaya
    assert "streets" not in row


async def test_reparse_previous_street_snapshot_without_sync_or_notifications(client, session):
    release = event("с 09:00 до 16:00 — г. Грозный: ул. Бородина, 3 пер.Бородина, ул.Х.Кааева, ул. Шефская")
    snapshot = build_map_snapshot([release], DAY, DAY)
    snapshot.pop("streetVersion", None)
    [stored] = snapshot["days"][str(DAY)]
    stored["streets"] = stored["streets"][:1]
    stored["subscriptionZones"] = []
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    segment = OutageSegment(**vars(release.segments[0]))
    segment.outage = Outage(external_id=release.external_id, source="chechenenergo")
    session.scalars.return_value = [segment]
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    [item] = (await response.json())["outages"]
    assert len(item["streets"]) == 4 and all(s.get("geometry") for s in item["streets"])
    assert any("Хасана Кааева" in option["name"] for option in item["subscriptionZones"])
    assert len(stored["streets"]) == 1 and stored["subscriptionZones"] == []
    session.commit.assert_not_called()


async def test_previous_geometry_refresh_keeps_subscription_options(client, session):
    release = event("с 09:00 до 16:00 — Грозный: ул. Вахи Алиева, ул. 11 линия, ул. Халаповых")
    snapshot = build_map_snapshot([release], DAY, DAY)
    snapshot["streetVersion"] = 2
    [stored] = snapshot["days"][str(DAY)]
    stored["streets"][0].pop("estimatedGeometry", None)
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    [item] = (await response.json())["outages"]
    assert "estimatedGeometry" in item["streets"][0] and "estimatedGeometry" not in stored["streets"][0]
    assert item["subscriptionZones"] == stored["subscriptionZones"] and item["subscriptionZones"]
    session.scalars.assert_not_called()
    session.commit.assert_not_called()


async def test_subscription_options_only_from_the_exact_snapshot_segment(client, session):
    release = event(
        "<p>с 08:00 до 10:00 Часть г. Грозного: ул. Мира, п. Алхан-Чурт</p>"
        "<p>с 09:00 до 11:00 Наурский район: ул. Кирова</p>"
        "<p>с 12:00 до 15:00 г. Аргун: ул. Садовая</p>"
    )
    snapshot = build_map_snapshot([release], DAY, DAY)
    first, second, third = snapshot["days"][str(DAY)]
    expected_first = [
        {"key": zone_selection_key("грозный"), "name": "Грозный", "kind": "settlement"},
        {"key": zone_selection_key("алхан-чурт"), "name": "алхан-чурт", "kind": "zone"},
    ]
    expected_second = [
        {"key": zone_selection_key("district:наурский"), "name": "Наурский район", "kind": "district"},
    ]
    expected_third = [
        {"key": zone_selection_key("аргун"), "name": "Аргун", "kind": "settlement"},
    ]
    assert first.pop("subscriptionZones") == expected_first
    assert second["subscriptionZones"] == expected_second
    assert third.pop("subscriptionZones") == expected_third
    stored = []
    for parsed, external in [(release.segments[0], release.external_id), (release.segments[2], "other-event")]:
        segment = OutageSegment(**vars(parsed))
        segment.outage = Outage(external_id=external, source="chechenenergo")
        stored.append(segment)
    session.scalars.return_value = stored
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    assert response.status == 200
    rows = (await response.json())["outages"]
    assert [r["subscriptionZones"] for r in rows] == [expected_first, expected_second, []]


async def test_mixed_day_keeps_known_streets_when_other_intervals_have_no_location(client, session):
    mixed = event("<p>с 08:00 до 10:00 Часть г. Грозного: ул. Мира</p><p>с 14:00 до 16:00 ул. Кирова</p>")
    snapshot = build_map_snapshot([mixed, event("", event_id=2)], DAY, DAY)
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    assert response.status == 200
    data = await response.json()
    assert data["complete"] is False
    assert [(r["title"], r["zoneId"]) for r in data["outages"]] == [
        ("Часть г. Грозного: ул. Мира", None),
        ("ул. Кирова", None),
    ]


@pytest.mark.parametrize(
    "check",
    [
        None,
        SourceCheck(status="success", checked_at=NOW, map_snapshot=None),
        SourceCheck(status="success", checked_at=NOW, map_snapshot={"days": {}, "from": str(DAY), "through": str(DAY)}),
        SourceCheck(status="error", checked_at=NOW, last_success_at=NOW),
        SourceCheck(
            status="success", checked_at=NOW - timedelta(days=5), map_snapshot=build_map_snapshot([], DAY, DAY)
        ),
        SourceCheck(status="success", checked_at=NOW, map_snapshot=build_map_snapshot([event("")], DAY, DAY)),
    ],
)
async def test_unavailable_source_returns_an_error(client, session, check):
    session.scalar.return_value = check
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    assert response.status == 503
    expected = {"error": "source_unavailable"}
    if check and check.last_success_at:
        expected["updatedAt"] = NOW.isoformat()
    assert await response.json() == expected


async def test_database_failure_is_not_a_successful_empty_day(client, session):
    session.scalar.side_effect = OSError("internal connection reason")
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    assert response.status == 503
    assert await response.json() == {"error": "source_unavailable"}


async def test_public_schedule_renders_current_local_notices_and_search_without_js(client, session):
    tomorrow = DAY + timedelta(days=1)
    release = event(
        "<p>с 00:01 до 00:10 — г. Грозный: ул. Ленина</p>"
        "<p>с 08:00 до 11:00 — Ахматовский район: ул. Попова</p>"
        "<p>с 09:00 до 13:00 — г. Гудермес, улица Ивана Грозного</p>"
        "<p>с 11:00 до 15:00 — Грозненский район: с. Побединское</p>"
        "<p>с 12:00 до 16:00 — г. Грозный: ул. Мира (частично)</p>"
    )
    upcoming = parse_event_payload({
        "id": 2, "start_date": str(tomorrow), "description": "с 10:00 до 12:00 — Весь Висаитовский район",
    })
    snapshot = build_map_snapshot([release, upcoming], DAY, tomorrow)
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    path = "/otklyucheniya/grozny/"
    response = await client.get("/miniapp" + path)
    assert response.status == 200 and response.content_type == "text/html"
    page = BeautifulSoup(await response.text(), "html.parser")
    assert "Отключение света в Грозном сегодня, 30 ноября 2026" in page.title.text
    assert page.select_one('link[rel="canonical"]')["href"] == ROOT_URL.rstrip("/") + path
    assert page.select_one('meta[property="og:title"]')["content"] == page.title.text
    assert "Грозном" in page.select_one('meta[name="description"]')["content"]
    assert page.find("a", href="https://t.me/chechen_energy_notify_bot?start=seo")
    assert page.find("a", href=SOURCE)
    assert [a.p.text for a in page.select("article")] == [
        "Ахматовский район: ул. Попова", "г. Грозный: ул. Мира (частично)", "Весь Висаитовский район",
    ]
    assert "08:00–11:00" in page.main.text and "1 декабря" in page.main.text
    filtered = await (await client.get(path, params={"street": "улица мИра"})).text()
    assert "ул. Мира" in filtered and "ул. Попова" not in filtered
    assert "noindex" in filtered
    district = await (await client.get("/otklyucheniya/groznensky-rayon/")).text()
    assert "с. Побединское" in district and "ул. Мира" not in district


async def test_public_schedule_distinguishes_empty_incomplete_and_stale(client, session):
    path = "/otklyucheniya/shali/"
    snapshot = build_map_snapshot([event("с 08:00 до 12:00 — г. Аргун")], DAY, DAY)
    check = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    session.scalar.return_value = check
    empty = await client.get(path)
    html = await empty.text()
    assert empty.status == 200 and "нет текущих или предстоящих плановых отключений" in html
    assert "Аварии и внеплановые отключения в него не попадают." in html
    snapshot["incompleteDays"] = [str(DAY)]
    partial = await (await client.get(path)).text()
    assert "неполные" in partial and "нет текущих" not in partial
    check.checked_at = NOW - timedelta(hours=1)
    stale = await client.get("/otklyucheniya/")
    assert stale.status == 503 and "График временно недоступен" in await stale.text()
    assert "г. Аргун" not in await stale.text()


async def test_public_schedule_directory_and_crawler_routes(client, session):
    assert (await client.get("/miniapp/otklyucheniya/unknown/")).status == 404
    robots = await client.get("/miniapp/robots.txt")
    assert f"Sitemap: {ROOT_URL}sitemap.xml" in await robots.text()
    sitemap = await client.get("/sitemap.xml")
    root = ElementTree.fromstring(await sitemap.read())
    urls = {node.text for node in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")}
    session.scalar.assert_not_awaited()
    snapshot = build_map_snapshot([event("с 08:00 до 12:00 — г. Шали")], DAY, DAY)
    session.scalar.return_value = SourceCheck(status="success", checked_at=NOW, map_snapshot=snapshot)
    overview = await client.get("/otklyucheniya/")
    page = BeautifulSoup(await overview.text(), "html.parser")
    assert "г. Шали" in page.main.text
    base = ROOT_URL + "otklyucheniya/"
    assert {base + slug + "/" for slug in ("grozny", "shali", "argun", "gudermes", "shalinsky-rayon")} <= urls
    assert urls == {base} | {ROOT_URL.rstrip("/") + link["href"] for link in page.select("nav a")}


async def test_built_index_and_assets_are_served_at_the_miniapp_prefix(client, tmp_path):
    (tmp_path / "index.html").write_text("<title>Карта</title>", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("export const ready = true", encoding="utf-8")
    index = await client.get("/miniapp?demo=1")
    assert str(index.url).endswith("/miniapp/?demo=1")
    assert await index.text() == "<title>Карта</title>"
    assert index.headers["Cache-Control"] == "no-cache"
    asset = await client.get("/miniapp/assets/app.js")
    assert asset.status == 200 and "javascript" in asset.content_type
    for path in ["/", "/miniapp/assets/", "/miniapp/absent", "/miniapp/api/typo", "/miniapp/.env"]:
        assert (await client.get(path)).status == 404


@pytest.mark.parametrize("url", [None, "", URL, ROOT_URL, "http://power.example.org/", "https://user:secret@example.org/"])
def test_launch_url_configuration(url):
    values = {"BOT_TOKEN": "test", "DATABASE_URL": "local", "ADMIN_IDS": [], "MINIAPP_URL": url}
    if url in {None, "", URL, ROOT_URL}:
        assert Settings(_env_file=None, **values).miniapp_url == (url or None)
    else:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **values)


@pytest.mark.parametrize("url", [URL, ROOT_URL])
async def test_menu_preserves_default_and_admin_commands_and_restores_only_our_button(url):
    bot = AsyncMock()
    await setup_bot_commands(bot, [123], url)
    default, admin = bot.set_my_commands.await_args_list
    assert default.args[0] == USER_COMMANDS and default.kwargs["scope"].type == "default"
    assert admin.args[0] == USER_COMMANDS + ADMIN_COMMANDS and admin.kwargs["scope"].chat_id == 123
    installed = bot.set_chat_menu_button.await_args.kwargs["menu_button"]
    assert installed.text == "Открыть приложение" and installed.web_app.url == url
    bot.get_chat_menu_button.return_value = installed
    await setup_bot_commands(bot, [], None)
    assert isinstance(bot.set_chat_menu_button.await_args.kwargs["menu_button"], MenuButtonCommands)

    bot.set_chat_menu_button.reset_mock()
    bot.get_chat_menu_button.return_value = MenuButtonWebApp(text="Другой сервис", web_app=WebAppInfo(url=URL))
    await setup_bot_commands(bot, [], None)
    bot.set_chat_menu_button.assert_not_awaited()


@pytest.mark.parametrize(
    "payload,expected",
    [
        (None, None),
        ("", None),
        ("site", "site"),
        ("seo", "seo"),
        ("share", "share"),
        ("Z", "Z"),
        ("aB0_-", "aB0_-"),
        ("a" * 64, "a" * 64),
        ("a" * 65, None),
        ("site other", None),
        ("site\n", None),
        ("сайт", None),
        ("site?", None),
    ],
)
async def test_start_source(session, payload, expected):
    message = AsyncMock()
    message.from_user = Mock(id=123, first_name="Иван", username=None)
    container = Mock(session_factory=lambda: session, log_hub=None)
    container.settings.miniapp_url = None
    engine = create_engine("sqlite://")
    User.__table__.create(engine)
    with Session(engine) as db:
        session.scalar.side_effect = db.scalar
        session.scalars.side_effect = db.scalars
        session.commit.side_effect = db.commit

        async def start_with(args):
            await start(message, AsyncMock(), container, CommandObject(command="start", args=args))
            return db.scalar(select(User.start_source))

        assert await start_with(payload) == expected
        first_source = expected or "site"
        assert await start_with("site") == first_source
        assert await start_with("other") == first_source
        assert await start_with(None) == first_source


@pytest.mark.parametrize(
    "url,chat_type,has_webapp,has_zone_button",
    [
        (None, ChatType.PRIVATE, False, True),
        (URL, ChatType.GROUP, False, False),
        (URL, ChatType.PRIVATE, True, True),
        (ROOT_URL, ChatType.PRIVATE, True, True),
    ],
)
async def test_start_guides_to_zone_subscriptions_without_address_flow(
    monkeypatch, session, url, chat_type, has_webapp, has_zone_button
):
    message, state = AsyncMock(), AsyncMock()
    message.chat.type = chat_type
    monkeypatch.setattr("app.bot.handlers.repo.get_user_by_telegram_id", AsyncMock(return_value=Mock()))
    monkeypatch.setattr("app.bot.handlers.repo.upsert_user", AsyncMock())
    container = Mock(session_factory=lambda: session, log_hub=None)
    container.settings.miniapp_url = url
    await start(message, state, container, CommandObject(command="start"))
    state.clear.assert_awaited_once()
    state.set_state.assert_not_awaited()
    greeting = message.answer.await_args.args[0]
    markup = message.answer.await_args.kwargs.get("reply_markup")
    assert "/zones" in greeting
    assert "Как назвать первый адрес?" not in greeting
    if has_webapp:
        assert "выбрать зону для уведомлений" in greeting
        assert "посмотреть отключения на карте" in greeting
        webapp_row, zone_row = markup.inline_keyboard
        assert webapp_row[0].text == "Открыть приложение"
        assert webapp_row[0].web_app.url == url
        assert zone_row[0].callback_data == "zone:open"
    elif has_zone_button:
        [zone_row] = markup.inline_keyboard
        assert zone_row[0].callback_data == "zone:open"
    else:
        assert markup is None


async def test_open_zones_callback_opens_catalog(monkeypatch, session):
    callback, state = AsyncMock(), AsyncMock()
    callback.from_user.id = 123
    show_catalog = AsyncMock()
    monkeypatch.setattr("app.bot.handlers.repo.list_user_zone_subscriptions", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.bot.handlers._show_zone_catalog", show_catalog)
    container = Mock(session_factory=lambda: session)
    await open_zones(callback, state, container)
    show_catalog.assert_awaited_once_with(callback.message, state, container)
    callback.answer.assert_awaited_once()


async def test_midnight_carry_over_and_exclusive_end_on_map(client, session):
    yesterday = DAY - timedelta(days=1)
    overnight = parse_event_payload({
        "id": 2, "start_date": yesterday.isoformat(),
        "description": "с 23:00 до 02:00 следующего дня — с. Валерик",
    })
    expired = event("с 00:00 до 00:10 — г. Грозный")
    snapshot = build_map_snapshot([expired, overnight], yesterday, DAY)
    session.scalar.return_value = SourceCheck(status="success", started_at=NOW, checked_at=NOW, map_snapshot=snapshot)
    response = await client.get(f"/miniapp/api/outages?date={DAY}")
    [row] = (await response.json())["outages"]
    assert row["startDate"] == str(yesterday) and row["endDate"] == str(DAY)
    assert row["startsAt"] == "23:00" and row["endsAt"] == "02:00"
