import json
from datetime import date, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from sqlalchemy.dialects import postgresql

from app.bot.handlers import format_address_suggestions, format_zone_example
from app.bot.keyboards import (
    address_suggestions_keyboard,
    zone_catalog_keyboard,
    zone_city_district_keyboard,
    zone_popular_keyboard,
    zone_subscriptions_keyboard,
    zone_territories_keyboard,
    zone_territory_detail_keyboard,
)
from app.db import repositories as repo
from app.db.models import User, UserZoneSubscription
from app.domain import ParsedOutageSegment
from app.services.messages import format_segment_message
from app.sources.chechenenergo import parse_event_payload, parse_segments
from app.subscriptions import catalog as catalog_module
from app.subscriptions.address_wizard import suggest_zones_for_address
from app.subscriptions.catalog import ZoneCatalog, ZoneCatalogEntry, segment_zone_options
from app.subscriptions.outage_stats import compute_top_outage_places, parse_stats_period, segment_duration_minutes
from app.subscriptions.reference import reference_registry
from app.subscriptions.zones import (
    matching_subscription_terms,
    segment_subscription_match,
    segment_subscription_terms,
)


def segment(**kwargs) -> ParsedOutageSegment:
    defaults = {
        "event_date": date(2026, 7, 29),
        "starts_at": time(9, 0),
        "ends_at": time(16, 0),
        "raw_zone": "Часть г. Грозного: п.Алхан-Чурт",
        "normalized_zone": "часть г.грозного п.алхан-чурт",
        "district": None,
        "locality": "грозный",
        "streets": [],
        "landmarks": ["алхан-чурт"],
        "segment_hash": "hash",
    }
    defaults.update(kwargs)
    return ParsedOutageSegment(**defaults)


def test_manual_subscription_matches_only_explicit_landmark() -> None:
    outage_segment = segment()

    assert matching_subscription_terms(["Алхан-Чурт", "Арсанова"], outage_segment) == ["алхан-чурт"]
    assert segment_subscription_terms(outage_segment) == {"грозный", "алхан-чурт"}


def test_manual_subscription_does_not_infer_street_to_zone_relation() -> None:
    outage_segment = segment(streets=["шатойская"])

    assert matching_subscription_terms(["Шатойская"], outage_segment) == []


def test_catalog_search_uses_current_normalization_and_exact_substring() -> None:
    catalog = ZoneCatalog.from_segments(
        [
            segment(
                raw_zone="Часть г. Грозного: п.Алхан-Чурт",
                locality="Грозный",
                landmarks=["п. Алхан-Чурт"],
            )
        ]
    )

    result = catalog.search("  П. АЛХАН—ЧУРТ ")

    assert result.normalized_query == "алхан-чурт"
    assert [entry.normalized_name for entry in result.entries] == ["алхан-чурт"]
    assert [entry.normalized_name for entry in catalog.search("ХАН-Ч").entries] == ["алхан-чурт"]
    assert [entry.normalized_name for entry in catalog.search("алхан чурт").entries] == ["алхан-чурт"]


def test_catalog_search_matches_spaces_and_hyphens_and_ranks_prefix_first() -> None:
    catalog = ZoneCatalog.from_segments(
        [
            segment(locality="Грозный", landmarks=["Старые-Атаги", "Новые Алды", "Аргун", "Урус-Мартан"]),
        ]
    )

    assert [entry.normalized_name for entry in catalog.search("старые атаги").entries] == ["старые-атаги"]
    assert [entry.normalized_name for entry in catalog.search("новые-алды").entries] == ["новые алды"]
    assert [entry.normalized_name for entry in catalog.search("ар").entries] == [
        "аргун",
        "старые-атаги",
        "урус-мартан",
    ]


def test_catalog_search_does_not_use_fuzzy_matching_or_unapproved_fields() -> None:
    catalog = ZoneCatalog.from_segments(
        [
            segment(
                district="ахматовский",
                streets=["шатойская"],
                locality="грозный",
                landmarks=["алхан-чурт"],
            )
        ]
    )

    assert catalog.search("алхан чурд").entries == ()
    assert catalog.search("шатойская").entries == ()
    assert catalog.search("ахматовский").entries == ()


def test_catalog_search_prepares_each_name_only_once(monkeypatch) -> None:
    entry = ZoneCatalogEntry("Катар-Юрт", "катар-юрт", kind="settlement", aliases=("Катыр-Юрт",))
    catalog = ZoneCatalog([entry])
    prepare = Mock(wraps=catalog_module._entry_search_keys)
    monkeypatch.setattr(catalog_module, "_entry_search_keys", prepare)

    assert catalog.search("катыр юрт", kind="settlement").entries == (entry,)
    assert catalog.search("катар").entries == (entry,)
    assert catalog.search("другое").entries == ()
    prepare.assert_called_once_with(entry)


async def test_available_catalog_reuses_only_unchanged_active_segments() -> None:
    active = [segment()]

    def select_segments(statement):
        names = statement.selected_columns.keys()
        return [tuple(getattr(item, name) for name in names) for item in active]

    session = AsyncMock()
    session.execute.side_effect = select_segments

    original = await repo.get_available_zone_catalog(session)
    assert await repo.get_available_zone_catalog(session) is original
    assert original.search("Алхан-Чурт").entries[0].example is not None

    active[0] = segment(landmarks=["Новые Алды"])
    corrected = await repo.get_available_zone_catalog(session)
    assert corrected.entries == ZoneCatalog.with_reference(active).entries
    assert corrected.search("Новые Алды").entries[0].example is not None

    active.clear()
    empty = await repo.get_available_zone_catalog(session)
    assert empty.entries == ZoneCatalog.with_reference().entries
    active.append(segment())
    restored = await repo.get_available_zone_catalog(session)
    assert restored.entries == original.entries


def test_selected_catalog_entry_keeps_latest_source_example() -> None:
    catalog = ZoneCatalog.from_segments(
        [
            segment(
                event_date=date(2026, 7, 28),
                raw_zone="Старое упоминание: п.Алхан-Чурт",
                landmarks=["алхан-чурт"],
            ),
            segment(
                event_date=date(2026, 7, 29),
                starts_at=time(10, 0),
                ends_at=time(15, 30),
                raw_zone="Часть г. Грозного: п.Алхан-Чурт",
                landmarks=["алхан-чурт"],
            ),
        ]
    )

    restored = ZoneCatalog.from_payloads(catalog.to_payloads())
    search_entry = restored.search("алхан-чурт").entries[0]
    selected = restored.get_by_selection_key(search_entry.selection_key)
    assert selected is not None
    text = format_zone_example(selected)
    button = zone_catalog_keyboard(restored.entries, page=0).inline_keyboard[0][0]

    assert selected.last_mentioned_on == date(2026, 7, 29)
    assert selected.example.raw_zone == "Часть г. Грозного: п.Алхан-Чурт"
    assert "29.07.2026" in button.text
    assert button.callback_data == f"zone:add:{selected.selection_key}"
    assert "29.07.2026, 10:00–15:30" in text
    assert "не подтверждает территориальную связь адреса с зоной" in text


def test_zone_notification_explains_personal_subscription_without_address() -> None:
    outage_segment = SimpleNamespace(
        raw_zone="Часть г. Грозного: п.Алхан-Чурт",
        event_date=date(2026, 7, 29),
        starts_at=time(9, 0),
        ends_at=time(16, 0),
        duration_text=None,
    )

    text = format_segment_message(outage_segment, [], ["Алхан-Чурт"])

    assert "Подписка на зону: Алхан-Чурт" in text
    assert "Адрес:" not in text


def test_approximate_duration_survives_catalog_round_trip_and_bot_formatting() -> None:
    outage = segment(starts_at=time(15, 30), ends_at=None, duration_text="1,5–2 часа", raw_zone="с. Валерик; " * 400)
    catalog = ZoneCatalog.from_segments([outage])
    entry = ZoneCatalog.from_payloads(catalog.to_payloads()).entries[0]
    expected = "с 15:30, ориентировочно на 1,5–2 часа"
    assert entry.example.ends_at is None
    for text in [format_zone_example(entry, status="Подписка добавлена"), format_segment_message(outage, [], [])]:
        assert expected in text
        assert len(text) <= 4096 and "…" in text


async def test_find_matching_zone_subscriptions_skips_empty_terms_and_filters_in_sql() -> None:
    session = AsyncMock()
    unlocated = segment(raw_zone="ул. Кирова", normalized_zone="ул.кирова", locality=None, landmarks=[], district=None)
    assert await repo.find_matching_zone_subscriptions(session, unlocated) == {}
    session.scalars.assert_not_awaited()

    user = User(id=7, telegram_id=700)
    sub_grozny = UserZoneSubscription(user=user, display_name="Грозный", normalized_name="грозный")
    sub_alkhan = UserZoneSubscription(user=user, display_name="Алхан-Чурт", normalized_name="алхан-чурт")
    session.scalars.return_value = [sub_alkhan, sub_grozny]

    matched = await repo.find_matching_zone_subscriptions(session, segment(), user_id=7)

    assert matched == {user: [sub_alkhan, sub_grozny]}
    statement = session.scalars.await_args.args[0]
    compiled = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "user_zone_subscriptions.normalized_name IN ('алхан-чурт', 'грозный')" in compiled
    assert "users.is_active IS true" in compiled
    assert "user_zone_subscriptions.user_id = 7" in compiled


async def test_find_matching_zone_subscriptions_includes_whole_district_street_prefix() -> None:
    session = AsyncMock()
    user = User(id=9, telegram_id=900)
    street_sub = UserZoneSubscription(
        user=user,
        display_name="улица Попова · Ахматовский р-н",
        normalized_name="street:akhmatovsky:street:попова",
    )
    session.scalars.return_value = [street_sub]

    [whole_district] = parse_segments(date(2026, 12, 3), "с 09:00 до 16:00 — Весь Ахматовский район г. Грозного")
    matched = await repo.find_matching_zone_subscriptions(session, whole_district)

    assert matched == {user: [street_sub]}
    statement = session.scalars.await_args.args[0]
    compiled = str(
        statement.compile(dialect=postgresql.dialect(paramstyle="named"), compile_kwargs={"literal_binds": True})
    )
    assert "user_zone_subscriptions.normalized_name LIKE 'street:akhmatovsky:%'" in compiled
    assert "'district:akhmatovsky'" in compiled


def test_places_json_matches_miniapp_geo_sources() -> None:
    root = Path(__file__).parents[2]
    places = json.loads((root / "app/data/places.json").read_text(encoding="utf-8"))
    geo = root / "miniapp/src/geo"
    city_ids = [f["properties"]["id"] for f in json.loads((geo / "districts.json").read_text())["features"]]
    muni_ids = [f["properties"]["id"] for f in json.loads((geo / "municipal-districts.json").read_text())["features"]]
    settlements = [f["properties"]["name"] for f in json.loads((geo / "settlements.json").read_text())["features"]]

    assert [d["id"] for d in places["cityDistricts"]] == city_ids
    assert [d["id"] for d in places["municipalDistricts"]] == muni_ids
    assert [s["name"] for s in places["settlements"]] == settlements


def test_reference_catalog_contains_all_categories_even_without_saved_outages() -> None:
    catalog = ZoneCatalog.with_reference([])
    registry = reference_registry()

    assert len(catalog.filter_by_kind("district")) == len(registry.districts) == 20
    assert len(catalog.filter_by_kind("settlement")) == len(registry.settlements) == 417
    assert len(catalog.filter_by_kind("street")) == len(registry.streets) == 1042

    # Search by alias and bare street name without fuzzy typo matching
    assert catalog.search("катыр-юрт").entries[0].normalized_name == "катар-юрт"
    assert any(e.normalized_name == "street:akhmatovsky:street:попова" for e in catalog.search("попова").entries)
    assert catalog.search("ахматовский").entries[0].normalized_name == "district:akhmatovsky"
    assert catalog.search("белгатой", kind="settlement").entries[0].normalized_name.startswith("place:")
    assert catalog.search("алхан чурд").entries == ()


def test_reference_catalog_merges_live_examples_and_avoids_dirty_duplicates() -> None:
    notices = json.loads((Path(__file__).parents[1] / "fixtures/december_2_3_events.json").read_text())
    segments = [seg for notice in notices for seg in parse_event_payload(notice).segments]
    catalog = ZoneCatalog.with_reference(segments)
    by_norm = {entry.normalized_name: entry for entry in catalog.entries}

    assert by_norm["district:akhmatovsky"].last_mentioned_on == date(2026, 12, 3)
    assert by_norm["ассиновская"].last_mentioned_on == date(2026, 12, 2)
    assert by_norm["катар-юрт"].last_mentioned_on == date(2026, 12, 3)
    assert by_norm["street:akhmatovsky:street:попова"].last_mentioned_on == date(2026, 12, 3)
    assert by_norm["новые алды"].kind == "zone"
    assert "ст.ассиновская" not in by_norm
    assert "катыр-юрт" not in by_norm


def test_district_and_grozny_street_subscriptions_match_accurately() -> None:
    [partial_streets] = parse_segments(
        date(2026, 12, 3),
        "с 09:00 до 16:00 — Ахматовский район: ул. Попова, ул. Библиотечная (дома 10–12)",
    )
    [whole_district] = parse_segments(
        date(2026, 12, 3),
        "с 09:00 до 16:00 — Весь Ахматовский район г. Грозного",
    )
    [excluded_district] = parse_segments(
        date(2026, 12, 3),
        "с 09:00 до 16:00 — г. Грозный, кроме Ахматовского района",
    )

    popova = "street:akhmatovsky:street:попова"
    biblio = "street:akhmatovsky:street:библиотечная"
    other_street = "street:akhmatovsky:street:фасадная"
    other_district_street = "street:visaitovsky:street:алтайская"
    district = "district:akhmatovsky"

    partial_match = segment_subscription_match(partial_streets)
    assert partial_match.matches(district)
    assert partial_match.reason_for(district) == "частично в районе"
    assert partial_match.matches(popova)
    assert partial_match.reason_for(popova) == "упомянута улица"
    assert partial_match.matches(biblio)
    assert "дома 10–12" in (partial_match.reason_for(biblio) or "")
    assert not partial_match.matches(other_street)
    assert not partial_match.matches(other_district_street)

    whole_match = segment_subscription_match(whole_district)
    assert whole_match.matches(district)
    assert whole_match.reason_for(district) == "весь район"
    assert whole_match.matches(popova)
    assert whole_match.matches(other_street)
    assert whole_match.reason_for(other_street) == "отключение по всему району"
    assert not whole_match.matches(other_district_street)

    excluded_match = segment_subscription_match(excluded_district)
    assert not excluded_match.matches(district)
    assert not excluded_match.matches(popova)


def test_homonym_settlements_require_district_disambiguation() -> None:
    [vedensky] = parse_segments(date(2026, 12, 3), "с 09:00 до 16:00 — Веденский район: с. Белгатой")
    [ambiguous] = parse_segments(date(2026, 12, 3), "с 09:00 до 16:00 — с. Белгатой")

    assert matching_subscription_terms(
        ["place:веденский:белгатой", "place:шалинский:белгатой", "белгатой"],
        vedensky,
    ) == ["place:веденский:белгатой"]
    assert matching_subscription_terms(
        ["place:веденский:белгатой", "place:шалинский:белгатой", "белгатой"],
        ambiguous,
    ) == []


def test_card_zone_options_include_targeted_streets_and_cap_large_lists() -> None:
    [small] = parse_segments(
        date(2026, 12, 3),
        "с 09:00 до 16:00 — Ахматовский район: ул. Попова",
    )
    options = segment_zone_options(small)
    assert [opt["kind"] for opt in options] == ["district", "street"]
    assert options[0]["name"] == "Ахматовский район"
    assert options[1]["name"] == "улица Попова · Ахматовский р-н"

    notices = json.loads((Path(__file__).parents[1] / "fixtures/december_2_3_events.json").read_text())
    city_segment = parse_event_payload(notices[1]).segments[0]
    large_options = segment_zone_options(city_segment)
    assert any(opt["kind"] == "district" for opt in large_options)
    assert not any(opt["kind"] == "street" for opt in large_options)


def test_reference_entry_without_example_formats_cleanly_for_bot() -> None:
    street_entry = ZoneCatalogEntry(
        display_name="улица Попова · Ахматовский р-н",
        normalized_name="street:akhmatovsky:street:попова",
        kind="street",
        subtitle="Грозный",
    )
    markup = zone_catalog_keyboard([street_entry], page=0, active_kind="street")
    assert markup.inline_keyboard[0][0].text == "➕ улица Попова · Ахматовский р-н"
    assert any(
        btn.callback_data == "zone:kind:street" and "✓" in btn.text
        for row in markup.inline_keyboard
        for btn in row
    )
    text = format_zone_example(street_entry, status="Подписка добавлена: улица Попова · Ахматовский р-н.")
    assert "полном отключении её района" in text


def test_district_full_mode_matches_only_whole_district_outages() -> None:
    [partial] = parse_segments(date(2026, 12, 3), "с 09:00 до 16:00 — Веденский район: с. Зандак")
    [excepted] = parse_segments(date(2026, 12, 3), "с 09:00 до 16:00 — Весь Веденский район, кроме с. Зандак")
    [whole] = parse_segments(date(2026, 12, 3), "с 09:00 до 16:00 — Весь Веденский район")

    terms = ["district:веденский", "district_full:веденский"]
    assert matching_subscription_terms(terms, partial) == ["district:веденский"]
    assert matching_subscription_terms(terms, excepted) == ["district:веденский"]
    assert matching_subscription_terms(terms, whole) == ["district:веденский", "district_full:веденский"]
    assert segment_subscription_match(whole).reason_for("district_full:веденский") == "весь район"


def test_zone_subscriptions_keyboard_adds_mode_toggle_only_for_districts() -> None:
    district_all = UserZoneSubscription(id=1, display_name="Ахматовский район", normalized_name="district:akhmatovsky")
    district_full = UserZoneSubscription(
        id=2, display_name="Веденский район", normalized_name="district_full:веденский"
    )
    settlement = UserZoneSubscription(id=3, display_name="Валерик", normalized_name="валерик")

    markup = zone_subscriptions_keyboard([district_all, district_full, settlement])
    assert markup is not None
    assert [btn.callback_data for btn in markup.inline_keyboard[0]] == ["zone:mode:1", "zone:delete:1"]
    assert "только весь" in markup.inline_keyboard[0][0].text
    assert [btn.callback_data for btn in markup.inline_keyboard[1]] == ["zone:mode:2", "zone:delete:2"]
    assert "все упоминания" in markup.inline_keyboard[1][0].text
    assert [btn.callback_data for btn in markup.inline_keyboard[2]] == ["zone:delete:3"]


def test_catalog_hierarchy_territories_and_bot_tree_keyboards() -> None:
    catalog = ZoneCatalog.with_reference([])
    territories = catalog.territories()
    assert len(territories) == 17
    assert territories[0].id == "грозный"
    assert territories[0].district_count == 5
    assert territories[0].settlement_count == 32
    assert territories[0].street_count == 1042
    assert territories[1].id == "аргун"
    assert territories[1].settlement_count == 4

    # All Telegram callback_data values stay strictly within the 64-byte UTF-8 limit.
    for page in range(2):
        markup = zone_territories_keyboard(territories, page=page)
        for row in markup.inline_keyboard:
            for btn in row:
                assert len(btn.callback_data.encode("utf-8")) <= 64

    grozny_entries = catalog.entries_for_territory("грозный")
    assert grozny_entries[0].normalized_name == "грозный"
    grozny_markup = zone_territory_detail_keyboard(
        grozny_entries,
        page=0,
        territory_id="грозный",
        city_districts=catalog.city_districts(),
    )
    assert any(btn.callback_data == "zone:cd:akhmatovsky" for row in grozny_markup.inline_keyboard for btn in row)

    vedeno_entries = catalog.entries_for_territory("веденский")
    assert vedeno_entries[0].normalized_name == "district:веденский"
    assert len(vedeno_entries) == 51  # district + 50 settlements

    akhmat_entries = catalog.entries_for_city_district("akhmatovsky")
    assert akhmat_entries[0].normalized_name == "district:akhmatovsky"
    assert len(akhmat_entries) == 308  # district + 307 streets
    akhmat_markup = zone_city_district_keyboard(akhmat_entries, page=0)
    assert any(btn.callback_data == "zone:t:грозный" for row in akhmat_markup.inline_keyboard for btn in row)


async def test_list_popular_zone_keys_merges_district_modes_and_enforces_privacy_threshold() -> None:
    session = AsyncMock()
    execute_result = Mock()
    execute_result.all.return_value = [
        ("district:akhmatovsky", 3),
        ("district_full:akhmatovsky", 2),
        ("грозный", 4),
        ("street:akhmatovsky:street:попова", 1),  # single-user street must stay private
    ]
    session.execute.return_value = execute_result

    popular = await repo.list_popular_zone_keys(session, limit=5, min_subscribers=2)

    assert [(item["normalized_name"], item["subscribers"]) for item in popular] == [
        ("district:akhmatovsky", 5),
        ("грозный", 4),
    ]
    catalog = ZoneCatalog.with_reference([])
    entries = [catalog.get_by_selection_key(str(item["key"])) for item in popular]
    markup = zone_popular_keyboard([e for e in entries if e is not None])
    assert markup.inline_keyboard[0][0].callback_data == f"zone:add:{popular[0]['key']}"


def test_outage_stats_computes_frequency_duration_and_canonical_rankings() -> None:
    assert parse_stats_period(None) == 30
    assert parse_stats_period("90") == 90
    assert parse_stats_period("all") is None

    approx_seg = segment(starts_at=time(15, 30), ends_at=None, duration_text="1,5–2 часа")
    assert segment_duration_minutes(approx_seg) == 105
    overnight = segment(starts_at=time(23, 0), ends_at=time(1, 30))
    assert segment_duration_minutes(overnight) == 150

    notices = json.loads((Path(__file__).parents[1] / "fixtures/december_2_3_events.json").read_text())
    segments = [seg for notice in notices for seg in parse_event_payload(notice).segments]
    segments.extend(parse_segments(date(2026, 12, 4), "с 09:00 до 15:00 — Весь Ахматовский район г. Грозного"))

    stats = compute_top_outage_places(segments, days=30, limit=50)
    assert stats["period"] == "30d"
    assert stats["totalSegments"] == 4
    assert stats["totalOutageDays"] == 3

    districts = {item["normalizedName"]: item for item in stats["districts"]}
    assert districts["district:akhmatovsky"]["outages"] == 2
    assert districts["district:akhmatovsky"]["fullOutages"] == 1
    assert districts["district:akhmatovsky"]["totalHours"] == 13.0
    assert districts["district:ачхой-мартановский"]["outages"] == 2

    settlements = {item["normalizedName"]: item for item in stats["settlements"]}
    # Dec 2 (Катар-Юрт, 1.75h) + Dec 3 (Катыр-Юрт, 7h) merge under canonical Катар-Юрт!
    assert settlements["катар-юрт"]["outages"] == 2
    assert settlements["катар-юрт"]["totalHours"] == 8.8
    assert settlements["ассиновская"]["outages"] == 1
    assert "катыр-юрт" not in settlements
    assert "ст.ассиновская" not in settlements

    streets = {item["normalizedName"]: item for item in stats["streets"]}
    assert streets["street:akhmatovsky:street:попова"]["outages"] == 1
    assert streets["street:akhmatovsky:street:попова"]["totalHours"] == 7.0
    assert streets["street:visaitovsky:street:тепсаева"]["outages"] == 1
    assert streets["street:visaitovsky:lane:1-й арбатский"]["outages"] == 1
    assert streets["street:visaitovsky:street:пограничная"]["outages"] == 1


def test_december_7_city_street_list_matches_subscriptions_with_its_limits() -> None:
    text = (Path(__file__).parents[1] / "fixtures/chechenenergo_2026_12_07.txt").read_text()
    [segment] = parse_segments(date(2026, 12, 7), text)
    match = segment_subscription_match(segment)
    assert (segment.starts_at, segment.ends_at) == (time(9), time(14))
    for name in ("а. д. дукуева", "ключевая", "тепсаева"):
        assert match.matches(f"street:visaitovsky:street:{name}")
    for number in range(1, 5):
        assert match.matches(f"street:visaitovsky:lane:{number}-й автоматчиков")
    assert not match.matches("street:visaitovsky:lane:автоматчиков")
    assert not match.full_city_districts
    assert not match.matches("street:visaitovsky:street:дождевая")
    assert "Янгулбаева; между ул. Библиотечная и Дождевая" in match.reason_for(
        "street:visaitovsky:street:пограничная"
    )
    assert "дома: 108, 110, 112, 113, 120, 121, 125" in match.reason_for("street:visaitovsky:street:библиотечная")

    [without_houses] = parse_segments(date(2026, 12, 7), text.split(", МКД")[0])
    endpoints = segment_subscription_match(without_houses)
    for name in ("библиотечная", "дождевая"):
        assert not endpoints.matches(name)
        assert not endpoints.matches(f"street:visaitovsky:street:{name}")


def test_parenthetical_street_aliases_match_subscriptions_and_card_options() -> None:
    notices = json.loads((Path(__file__).parents[1] / "fixtures/december_2_3_events.json").read_text())
    city_segment = parse_event_payload(notices[1]).segments[0]

    match = segment_subscription_match(city_segment)
    assert match.matches("street:visaitovsky:street:тепсаева")
    assert "Арбатская" in (match.reason_for("street:visaitovsky:street:тепсаева") or "")
    assert match.matches("street:visaitovsky:lane:1-й арбатский")
    assert match.matches("street:visaitovsky:lane:2-й арбатский")
    assert match.matches("street:visaitovsky:street:пограничная")
    assert "Янгулбаева" in (match.reason_for("street:visaitovsky:street:пограничная") or "")
    assert "между ул. Библиотечная и Дождевая" in (
        match.reason_for("street:visaitovsky:street:пограничная") or ""
    )

    [targeted] = parse_segments(
        date(2026, 12, 3),
        "с 09:00 до 16:00 — Висаитовский район: ул. Арбатская (Тепсаева)",
    )
    options = segment_zone_options(targeted)
    assert any(opt["kind"] == "street" and "Тепсаева" in opt["name"] for opt in options)


def test_verified_street_names_use_the_same_subscription_everywhere():
    catalog = ZoneCatalog.with_reference()
    for name, canonical in (("Х.Кааева", "хасана кааева"), ("11 линия", "кочумарова"), ("11-я линия", "кочумарова")):
        term = f"street:visaitovsky:street:{canonical}"
        address = f"Висаитовский район, ул. {name}"
        assert term in [e.normalized_name for e in suggest_zones_for_address(address, catalog).entries]
        assert term in [e.normalized_name for e in catalog.search(name).entries]
        item = segment(raw_zone=f"Висаитовский район: ул. {name}, ул. {canonical}")
        assert matching_subscription_terms([term], segment(raw_zone=f"г.Грозный: ул.{name}")) == [term]
        assert not matching_subscription_terms([term], segment(raw_zone=f"Ахматовский район: ул.{name}"))
        [entry] = [opt for opt in segment_zone_options(item) if opt["kind"] == "street"]
        assert entry["key"] == next(e.selection_key for e in catalog.entries if e.normalized_name == term)
        [record] = compute_top_outage_places([item])["streets"]
        assert record["normalizedName"] == term and record["outages"] == 1
    for address in ("3 пер.Бородина", "3-й пер. Бородина", "Грозный, 3 пер.Бородина", "Грозный 3 пер.Бородина"):
        streets = [e.normalized_name for e in suggest_zones_for_address(address, catalog).entries if e.kind == "street"]
        assert streets == ["street:visaitovsky:lane:3-й бородина"]
    for address in ("11 линия", "Грозный 11-я линия, д. 5"):
        streets = [e.normalized_name for e in suggest_zones_for_address(address, catalog).entries if e.kind == "street"]
        assert streets == ["street:visaitovsky:street:кочумарова"]
    assert not any(e.kind == "street" for e in suggest_zones_for_address("Гудермес, 11 линия", catalog).entries)
    assert not matching_subscription_terms(
        ["street:visaitovsky:street:халаповых"], segment(raw_zone="г. Грозный: ул. Халапова")
    )


def test_map_evidence_never_changes_subscription_matches_or_stats():
    title = (Path(__file__).parents[1] / "fixtures/chechenenergo_2026_12_14.txt").read_text()
    item = segment(raw_zone=title)
    match = segment_subscription_match(item)
    assert not match.matches("street:visaitovsky:street:халаповых")
    for district in ("visaitovsky", "akhmatovsky", "putinsky"):
        term = f"street:{district}:street:вахи алиева"
        assert match.matches(term) and "район не уточнён" in match.reason_for(term)
    stats = compute_top_outage_places([item], limit=50)["streets"]
    assert all(not row["normalizedName"].endswith((":вахи алиева", ":халаповых")) for row in stats)


def test_catalog_and_stats_drop_legacy_junk_landmarks() -> None:
    dirty = segment(
        raw_zone="Часть г. Грозного: п. Алхан-Чурт, ТП-124, СОШ № 15, д. 14",
        locality="грозный",
        landmarks=["алхан-чурт", "тп-124", "сош no 15", "д. 14", "без света останутся абоненты"],
    )
    catalog = ZoneCatalog.with_reference([dirty])
    by_norm = {entry.normalized_name: entry for entry in catalog.entries}
    assert "алхан-чурт" in by_norm
    for junk in ("тп-124", "сош no 15", "д. 14", "без света останутся абоненты"):
        assert junk not in by_norm

    stats = compute_top_outage_places([dirty], days=30, limit=50)
    settlement_keys = {item["normalizedName"] for item in stats["settlements"]}
    assert "алхан-чурт" in settlement_keys
    assert "тп-124" not in settlement_keys
    assert "сош no 15" not in settlement_keys


def test_build_places_script_check_succeeds() -> None:
    import importlib.util

    script_path = Path(__file__).parents[2] / "scripts/build_places.py"
    spec = importlib.util.spec_from_file_location("build_places", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main(["--check"]) == 0


def test_address_wizard_suggests_exact_catalog_entries_without_guessing() -> None:
    catalog = ZoneCatalog.with_reference([segment(landmarks=["новые алды"])])

    grozny_street = suggest_zones_for_address("Грозный, Ахматовский район, ул. Попова, 14", catalog)
    assert [e.normalized_name for e in grozny_street.entries] == [
        "street:akhmatovsky:street:попова",
        "district:akhmatovsky",
        "грозный",
    ]
    text = format_address_suggestions(grozny_street.raw_text, grozny_street.entries)
    assert "автоматически ничего не подключается" in text
    markup = address_suggestions_keyboard(grozny_street.entries)
    assert markup.inline_keyboard[0][0].callback_data == f"zone:add:{grozny_street.entries[0].selection_key}"

    alias_street = suggest_zones_for_address("Висаитовский район, ул. Арбатская (Тепсаева)", catalog)
    assert "street:visaitovsky:street:тепсаева" in [e.normalized_name for e in alias_street.entries]

    disambiguated = suggest_zones_for_address("Веденский район, с. Белгатой", catalog)
    assert [e.normalized_name for e in disambiguated.entries] == [
        "place:веденский:белгатой",
        "district:веденский",
    ]

    homonym = suggest_zones_for_address("с. Белгатой", catalog)
    assert {e.normalized_name for e in homonym.entries} == {
        "place:веденский:белгатой",
        "place:шалинский:белгатой",
    }

    other_city = suggest_zones_for_address("Гудермес, ул. Ленина", catalog)
    assert [e.normalized_name for e in other_city.entries] == ["гудермес"]

    bare_street = suggest_zones_for_address("ул. Попова 15", catalog)
    assert {e.normalized_name for e in bare_street.entries} == {
        "street:akhmatovsky:street:попова",
        "street:visaitovsky:street:попова",
    }

    typo = suggest_zones_for_address("Алхан Чурд", catalog)
    assert typo.entries == ()
    assert "не угадывает" in format_address_suggestions(typo.raw_text, typo.entries)


def test_notification_preferences_reminders_and_quiet_hours() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import pytest

    from app.bot.handlers import format_notification_settings
    from app.bot.keyboards import notification_settings_keyboard
    from app.domain import NotificationType
    from app.services.notification_prefs import (
        is_in_quiet_hours,
        is_silent_delivery,
        should_skip_notification,
        validate_quiet_hours,
    )

    tz = ZoneInfo("Europe/Moscow")
    assert validate_quiet_hours(None, None) == (None, None)
    assert validate_quiet_hours(22, 8) == (22, 8)
    with pytest.raises(ValueError):
        validate_quiet_hours(22, 22)
    with pytest.raises(ValueError):
        validate_quiet_hours(22, None)

    assert is_in_quiet_hours(23, 22, 8) is True
    assert is_in_quiet_hours(7, 22, 8) is True
    assert is_in_quiet_hours(8, 22, 8) is False
    assert is_in_quiet_hours(14, 22, 8) is False
    assert is_in_quiet_hours(14, 13, 15) is True
    assert is_in_quiet_hours(16, 13, 15) is False

    user_muted = SimpleNamespace(reminders_enabled=False, quiet_hours_start=22, quiet_hours_end=8)
    assert should_skip_notification(user_muted, NotificationType.REMINDER) is True
    assert should_skip_notification(user_muted, NotificationType.INITIAL) is False

    late_night = datetime(2026, 12, 3, 23, 15, tzinfo=tz)
    today_seg = segment(event_date=date(2026, 12, 3))
    tomorrow_seg = segment(event_date=date(2026, 12, 4))
    # Quiet hours include changes for today.
    assert is_silent_delivery(user_muted, today_seg, NotificationType.INITIAL, late_night) is True
    assert is_silent_delivery(user_muted, tomorrow_seg, NotificationType.INITIAL, late_night) is True
    assert is_silent_delivery(user_muted, today_seg, NotificationType.BACKFILL, late_night) is True
    assert is_silent_delivery(user_muted, today_seg, NotificationType.REMINDER, late_night) is True

    text = format_notification_settings(reminders_enabled=False, quiet_hours_start=22, quiet_hours_end=8)
    assert "отключены" in text and "22:00–08:00" in text
    kb = notification_settings_keyboard(reminders_enabled=False, quiet_hours_start=22, quiet_hours_end=8)
    assert kb.inline_keyboard[0][0].callback_data == "settings:reminders"
    assert any("✓ 22:00–08:00" in btn.text for btn in kb.inline_keyboard[1])


async def test_sync_service_respects_reminders_toggle_and_quiet_hours(monkeypatch) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.config import Settings
    from app.domain import NotificationType
    from app.services import sync as sync_module
    from app.services.sync import SyncService

    tz = ZoneInfo("Europe/Moscow")
    settings = Settings(
        BOT_TOKEN="123:test",
        DATABASE_URL="postgresql+asyncpg://u:p@127.0.0.1:5432/db",
    )
    bot = AsyncMock()
    service = SyncService(settings=settings, session_factory=Mock(), bot=bot)
    session = AsyncMock()

    seg = SimpleNamespace(
        id=10,
        event_date=date(2026, 12, 4),
        starts_at=time(9, 0),
        ends_at=time(16, 0),
        duration_text=None,
        raw_zone="Весь Веденский район",
        normalized_zone="весь веденский район",
        district="веденский",
        locality=None,
        streets=[],
        landmarks=[],
        segment_hash="h",
        version=1,
    )
    sub = UserZoneSubscription(id=1, display_name="Веденский район", normalized_name="district:веденский")
    user_no_rem = SimpleNamespace(
        id=1, telegram_id=101, is_active=True, reminders_enabled=False, quiet_hours_start=22, quiet_hours_end=8
    )

    create_notif = AsyncMock(return_value=SimpleNamespace(id=1))
    monkeypatch.setattr(sync_module.repo, "create_notification", create_notif)

    fixed_now = datetime(2026, 12, 3, 23, 30, tzinfo=tz)
    check = SimpleNamespace(id=1, status="success", started_at=fixed_now, map_snapshot={"scope": "all-territories"})
    monkeypatch.setattr(sync_module.repo, "latest_check_id", AsyncMock(return_value=1))
    # Disabled reminders skip before creating a DB notification
    sent = await service._deliver_to_user(session, user_no_rem, seg, [], [sub], NotificationType.REMINDER, check=check)
    assert sent == 0
    create_notif.assert_not_awaited()
    bot.send_message.assert_not_awaited()

    # Backfill during quiet hours sends silently (disable_notification=True)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now

    monkeypatch.setattr(sync_module, "datetime", FixedDateTime)
    sent_backfill = await service._deliver_to_user(
        session, user_no_rem, seg, [], [sub], NotificationType.BACKFILL, check=check
    )
    assert sent_backfill == 1
    assert bot.send_message.await_args.kwargs.get("disable_notification") is True
