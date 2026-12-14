import json
from pathlib import Path

import pytest

from app.sources.chechenenergo import parse_event_payload
from app.sources.notice_streets import expand_numbered_lanes, parse_notice_streets


def test_december_14_notice_keeps_all_streets_in_source_order():
    title = (Path(__file__).parents[1] / "fixtures/chechenenergo_2026_12_14.txt").read_text()
    rows = parse_notice_streets(title)
    assert [(r["name"], r["kind"]) for r in rows] == [
        ("Шефская", "street"), ("Бородина", "street"), ("Нефтяная", "street"),
        ("4-й Нефтяной", "lane"), ("5-й Нефтяной", "lane"), ("3-й Бородина", "lane"),
        ("Халапова", "street"), ("11 линия", "street"), ("Вахи Алиева", "street"),
        ("Ярославская", "street"), ("Эпроновская", "street"), ("Х.Кааева", "street"),
        ("Энтузиастов", "street"), ("Салтыкова-Щедрина", "street"), ("Щербакова", "street"),
        ("Шекспира", "street"),
    ]
    assert all(r["districtId"] is None for r in rows)
    assert {r["name"]: r["detail"] for r in rows if r["restricted"]} == {
        "Нефтяная": "между 6 и 8 линиями", "Шекспира": "между 9 и 11 линиями",
    }


@pytest.mark.parametrize("place", [
    "с. Лазо", "х.Кааева", "село Лазо", "хутор Кааева", "г. Гудермес", "ст. Ассиновская",
    "переулки с. Бердыкель", "улицы х. Кааева",
])
def test_initials_after_road_markers_do_not_hide_the_next_settlement(place):
    text = (
        "Ахматовский район: ул. Х. Кааева, пер.С.Лазо, ул. Г. Х. Ахматова, "
        f"улица П.Мусорова, переулок Х.Кааева, ул.Мира, {place}, ул. Сельская"
    )
    rows = parse_notice_streets(text)
    assert [(r["name"], r["kind"]) for r in rows] == [
        ("Х. Кааева", "street"), ("С.Лазо", "lane"), ("Г. Х. Ахматова", "street"),
        ("П.Мусорова", "street"), ("Х.Кааева", "lane"), ("Мира", "street"),
    ]
    assert all(r["districtId"] == "akhmatovsky" for r in rows)


def test_initials_in_street_lists_do_not_swallow_following_names_or_villages():
    text = "г.Грозный: улицы: П.Мусорова, С.Лазо, Х. Кааева, Алексеева, с. Самашки, ул. Сельская"
    assert [s["name"] for s in parse_notice_streets(text)] == ["П.Мусорова", "С.Лазо", "Х. Кааева", "Алексеева"]
    text = "г.Грозный: ул. Бородина, часть ул. с. Самашки, ул. Сельская"
    assert [s["name"] for s in parse_notice_streets(text)] == ["Бородина"]


def test_numbered_roads_keep_house_numbers_and_endpoints_out_of_the_list():
    text = (
        "г. Грозный: ул. Мира 14, 3-й пер. Бородина, д. 5, 7, 11 линия, "
        "ул. 11-я линия (дома 2–8), ул. Нефтяная между 4 и 5 пер. Нефтяной"
    )
    rows = parse_notice_streets(text)
    assert [(r["name"], r["kind"], r.get("detail")) for r in rows] == [
        ("Мира", "street", "14"),
        ("3-й Бородина", "lane", "д. 5, 7"),
        ("11 линия", "street", None),
        ("11-я линия", "street", "дома 2–8"),
        ("Нефтяная", "street", "между 4 и 5 пер. Нефтяной"),
    ]


def test_numbered_lanes_cannot_take_numbers_from_an_explicit_house_list():
    text = "г. Грозный: ул. Мира, д. 5, 7, 3 пер.Бородина, частично 4 и 5 пер. Нефтяной"
    assert [(r["name"], r.get("detail")) for r in parse_notice_streets(text)] == [
        ("Мира", "д. 5, 7"), ("3-й Бородина", None), ("4-й Нефтяной", "частично"), ("5-й Нефтяной", "частично"),
    ]


def test_numbered_lanes_in_an_address_without_a_city():
    text = "3-й пер.Бородина; 4 и 5 пер. Нефтяной, ул. Мира, дома: 1, 2, 3 пер.Нахимова"
    assert expand_numbered_lanes(text) == (
        "пер. 3-й Бородина; пер. 4-й Нефтяной, пер. 5-й Нефтяной, ул. Мира, дома: 1, 2, пер. 3-й Нахимова"
    )
    assert parse_notice_streets(text) == []


def test_a_street_list_and_one_partial_street_have_different_scopes():
    text = (
        "Часть улиц г.Грозного: ул.Моздокская, Кутузова; "
        "часть улицы Даши Акаева (Катаяма), Соленая Балка, Газгородок, верхняя часть городка Дадийн Айбики"
    )
    assert [(r["name"], r.get("detail")) for r in parse_notice_streets(text)] == [
        ("Моздокская", None), ("Кутузова", None), ("Даши Акаева", "часть"),
    ]


def test_november_mixed_street_list_keeps_lane_markers_local_to_each_name():
    text = (
        "Часть улиц и переулков г.Грозного: Калинина, Куйбышева, переулки Куйбышева, Узуева, "
        "С.Лазо, переулки С.Лазо, Алексеева, пер-ки Магаданский, МКД: Библиотечная, д. 108, 110; "
        "п.Даши Акаева, Соленая Балка, Газгородок"
    )
    rows = parse_notice_streets(text)
    assert [(r["name"], r["kind"]) for r in rows] == [
        ("Калинина", "street"), ("Куйбышева", "street"), ("Куйбышева", "lane"),
        ("Узуева", "street"), ("С.Лазо", "street"), ("С.Лазо", "lane"),
        ("Алексеева", "street"), ("Магаданский", "lane"), ("Библиотечная", "street"),
    ]
    assert rows[-1]["detail"] == "МКД, д. 108, 110"


def test_abbreviated_avenues_and_street_parts():
    rows = parse_notice_streets("Часть г.Грозного: пр. Путина, пр.Исаева, середина ул.Кадырова")
    assert [(r["name"], r["kind"], r.get("detail")) for r in rows] == [
        ("Путина", "avenue", None), ("Исаева", "avenue", None), ("Кадырова", "street", "середина"),
    ]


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
