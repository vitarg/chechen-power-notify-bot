from datetime import date, time
from types import SimpleNamespace

from app.domain import ParsedOutageSegment
from app.services.messages import format_segment_message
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


def test_zone_notification_explains_personal_subscription_without_address() -> None:
    outage_segment = SimpleNamespace(
        raw_zone="Часть г. Грозного: п.Алхан-Чурт",
        event_date=date(2026, 7, 29),
        starts_at=time(9, 0),
        ends_at=time(16, 0),
    )

    text = format_segment_message(outage_segment, [], ["Алхан-Чурт"])

    assert "Подписка на зону: Алхан-Чурт" in text
    assert "Адрес:" not in text
