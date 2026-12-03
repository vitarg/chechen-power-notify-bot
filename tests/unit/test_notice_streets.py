import json
from pathlib import Path

import pytest

from app.sources.chechenenergo import parse_event_payload
from app.sources.notice_streets import parse_notice_streets


def test_real_december_notice_keeps_districts_types_and_limits():
    notices = json.loads((Path(__file__).parents[1] / "fixtures/december_2_3_events.json").read_text())
    city, regions = parse_event_payload(notices[1]).segments
    result = parse_notice_streets(city.raw_zone)
    rows = {(r["name"], r["kind"]): r for r in result}
    assert rows["Фасадная", "street"] == {
        "name": "Фасадная", "kind": "street", "districtId": "akhmatovsky", "restricted": False,
    }
    assert rows["Старопромысловское", "highway"]["districtId"] == "akhmatovsky"
    assert rows["Пятигорский", "lane"]["districtId"] == "baysangurovsky"
    assert rows["4-й Автоматчиков", "lane"]["districtId"] == "visaitovsky"
    assert rows["2-й Тепсаева", "lane"]["restricted"] is False
    assert sum(r["name"] == "Алтайская" for r in result) == 1
    assert rows["Янгулбаева", "street"]["restricted"]
    assert rows["Янгулбаева", "street"]["detail"] == "между ул. Библиотечная и Дождевая"
    assert rows["Автоматчиков", "street"]["restricted"] and "дом 14" in rows["Автоматчиков", "street"]["detail"]
    assert rows["Библиотечная", "street"]["restricted"] and "125" in rows["Библиотечная", "street"]["detail"]
    assert {"Дождевая", "Пограничная", "Дачные участки", "Новые Алды"}.isdisjoint(r["name"] for r in result)
    assert parse_notice_streets(regions.raw_zone) == []


def test_city_and_district_context_cannot_leak_to_another_town_or_district():
    text = "г. Грозный: ул. Мира; Путинский район: ул. Мира; г. Гудермес: ул. Ленина; Шалинский район: ул. Победы"
    assert [(r["name"], r["districtId"]) for r in parse_notice_streets(text)] == [
        ("Мира", None), ("Мира", "putinsky"),
    ]


def test_building_scope_survives_semicolon_until_a_new_street_list():
    text = "г. Грозный: МКД: ул. Мира; ул. Кирова; улицы: Садовая и пер. Восточный"
    assert [(r["name"], r["restricted"]) for r in parse_notice_streets(text)] == [
        ("Мира", True), ("Кирова", True), ("Садовая", False), ("Восточный", False),
    ]


def test_partial_list_applies_to_each_member_and_ends_at_new_list():
    rows = parse_notice_streets("Ахматовский район: частично улицы: Попова, Южная; улицы: Фасадная, Тихая")
    assert [(r["name"], r["restricted"]) for r in rows] == [
        ("Попова", True), ("Южная", True), ("Фасадная", False), ("Тихая", False),
    ]


@pytest.mark.parametrize("text", [
    "Улицы: Мира, Фасадная",
    "Часть г. Гудермес: улица Ивана Грозного",
    "г. Грозный, кроме ул. Мира, ул. Садовая",
    "г. Грозный, кроме Ахматовского района: ул. Мира",
])
def test_streets_without_positive_grozny_scope_are_omitted(text):
    assert parse_notice_streets(text) == []


@pytest.mark.parametrize("mention,detail", [
    ("часть ул. Мира", "часть"),
    ("ул. Мира, д. 4", "д. 4"),
    ("ул. Мира 14", "14"),
    ("ул. Мира, между ул. Кирова и ул. Садовой", "между ул. Кирова и ул. Садовой"),
    ("ул. Мира (частично)", "частично"),
    ("ул. Мира (нечётная сторона)", "нечётная сторона"),
    ("ул. Мира (1–10)", "1–10"),
    ("ул. Мира: только частный сектор", "только частный сектор"),
    ("ул. Мира; кроме дома 7", "кроме дома 7"),
    ("ул. Мира, кроме дома 7", "кроме дома 7"),
])
def test_only_the_named_street_is_extracted_from_a_restricted_address(mention, detail):
    [road] = parse_notice_streets("Ахматовский район: " + mention)
    assert (road["name"], road["restricted"], road["detail"]) == ("Мира", True, detail)


def test_parenthetical_street_aliases_opt_in_without_breaking_default_format():
    notices = json.loads((Path(__file__).parents[1] / "fixtures/december_2_3_events.json").read_text())
    city, _ = parse_event_payload(notices[1]).segments

    default_rows = parse_notice_streets(city.raw_zone)
    assert all("aliases" not in row for row in default_rows)

    with_aliases = {(r["name"], r["kind"]): r for r in parse_notice_streets(city.raw_zone, include_aliases=True)}
    assert with_aliases["Дукуева", "street"]["aliases"] == ["Шахтеров"]
    assert with_aliases["Дукуева", "street"]["restricted"] is False
    assert with_aliases["Арбатская", "street"]["aliases"] == ["Тепсаева"]
    assert with_aliases["Янгулбаева", "street"]["aliases"] == ["Пограничная"]
    assert with_aliases["Янгулбаева", "street"]["restricted"] is True
    assert with_aliases["1-й Тепсаева", "lane"]["aliases"] == ["1-й Арбатский"]
    assert with_aliases["2-й Тепсаева", "lane"]["aliases"] == ["2-й Арбатский"]
    assert "aliases" not in with_aliases["Фасадная", "street"]

    [former] = parse_notice_streets(
        "Висаитовский район: ул. Сулейманова (бывш. Новаторов)",
        include_aliases=True,
    )
    assert former["aliases"] == ["Новаторов"]
    assert former["restricted"] is False

    [note] = parse_notice_streets(
        "Ахматовский район: ул. Мира (верхняя часть)",
        include_aliases=True,
    )
    assert "aliases" not in note
    assert note["restricted"] is True
    assert note["detail"] == "верхняя часть"
