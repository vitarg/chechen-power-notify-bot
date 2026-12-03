from datetime import date, time
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy.dialects import postgresql

from app.bot.handlers import format_zone_example
from app.bot.keyboards import zone_catalog_keyboard
from app.db import repositories as repo
from app.db.models import User, UserZoneSubscription
from app.domain import ParsedOutageSegment
from app.services.messages import format_segment_message
from app.subscriptions.catalog import ZoneCatalog
from app.subscriptions.zones import matching_subscription_terms, segment_subscription_terms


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
    district_only = segment(locality=None, landmarks=[], district="веденский")
    assert await repo.find_matching_zone_subscriptions(session, district_only) == {}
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
