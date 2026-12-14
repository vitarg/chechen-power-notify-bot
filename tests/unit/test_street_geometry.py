from pathlib import Path

import pytest

from app.miniapp import streets

LINE = [[45.70, 43.30], [45.71, 43.31]]


def test_geometry_requires_matching_district_type_and_one_unrestricted_road(monkeypatch):
    records = [
        {"name": name, "districtId": district, "lines": [LINE]}
        for district, name in (
            ("akhmatovsky", "улица Зелёная"),
            ("akhmatovsky", "Майский переулок"),
            ("akhmatovsky", "Школьная улица"),
            ("akhmatovsky", "улица Школьная"),
            ("putinsky", "улица Фасадная"),
        )
    ]
    index = streets._index_streets(records)
    monkeypatch.setattr(streets, "_street_index", lambda: index)
    row = {"title": "Ахматовский район г. Грозного: улицы: Зеленая, Майский, Школьная, Фасадная"}
    result = streets.with_notice_streets(row)
    by_name = {s["name"]: s.get("geometry") for s in result["streets"]}
    assert by_name == {
        "Зеленая": {"type": "MultiLineString", "coordinates": [LINE]},
        "Майский": None, "Школьная": None, "Фасадная": None,
    }
    limited = streets.with_notice_streets({"title": "Ахматовский район г. Грозного: ул. Зеленая, дом 14"})
    assert limited["streets"][0]["restricted"]
    assert "geometry" not in limited["streets"][0]
    assert "streets" not in row


def test_december_7_geometry_without_explicit_district():
    title = (Path(__file__).parents[1] / "fixtures/chechenenergo_2026_12_07.txt").read_text()
    rows = streets.with_notice_streets({"title": title})["streets"]
    mapped = {row["name"] for row in rows if row.get("geometry")}
    assert {"Дукуева", "Арбатская", "1-й Тепсаева", "2-й Тепсаева"} <= mapped
    assert {"Янгулбаева", "Библиотечная", "Ключевая"}.isdisjoint(mapped)
    assert all(row["districtId"] is None for row in rows)


def test_citywide_geometry_skips_a_name_shared_by_two_districts():
    [road] = streets.with_notice_streets({"title": "г. Грозный: пер. Донской"})["streets"]
    assert len(streets.reference_registry().streets_by_kind_and_name["lane", "донской"]) > 1
    assert "geometry" not in road


def test_december_14_preserves_uncertainty_and_clips_both_line_ranges():
    title = (Path(__file__).parents[1] / "fixtures/chechenenergo_2026_12_14.txt").read_text()
    rows = streets.with_notice_streets({"title": title})["streets"]
    assert len(rows) == 16
    by_name = {s["name"]: s for s in rows}
    assert sum("geometry" in s or "sectionGeometry" in s for s in rows) == 15
    assert by_name["Халапова"]["geometry"] == _geometry("Халаповых")
    assert by_name["Халапова"]["catalogName"] == "халаповых"
    assert by_name["Халапова"]["mapLabel"] == "ул. Халаповых"
    [estimate] = [s for s in rows if "estimatedGeometry" in s]
    assert estimate["name"] == "Вахи Алиева"
    assert not {"geometry", "sectionGeometry", "catalogName"} & estimate.keys()
    [part] = estimate["estimatedGeometry"]["coordinates"]
    assert (part[0], part[-1]) == ([45.6312205, 43.3548328], [45.6430031, 43.3491733])
    for neighbor in ("Халапова", "11 линия"):
        assert any(p in part for line in by_name[neighbor]["geometry"]["coordinates"] for p in line)
    assert all(s["districtId"] is None for s in rows)
    for name in ("Шефская", "Ярославская", "Эпроновская", "Щербакова", "Салтыкова-Щедрина", "Энтузиастов", "Х.Кааева"):
        assert len(by_name[name]["geometry"]["coordinates"]) == 2
    assert by_name["Х.Кааева"]["geometry"] == _geometry("Хасана Кааева")
    assert by_name["11 линия"]["geometry"] == _geometry("Кочумарова")
    assert by_name["3-й Бородина"]["geometry"]["coordinates"]
    for name, first, last in (
        ("Нефтяная", "Дангиреева", "Эсмурзаева"),
        ("Шекспира", "Кочумарова", "Джабраилова"),
    ):
        row = by_name[name]
        assert row["restricted"] and "geometry" not in row
        [part] = row["sectionGeometry"]["coordinates"]
        [whole] = _geometry(name)["coordinates"]
        assert 1 < len(part) < len(whole)
        assert part == whole[whole.index(part[0]):whole.index(part[-1]) + 1]
        assert any(part[0] in line for line in _geometry(first)["coordinates"])
        assert any(part[-1] in line for line in _geometry(last)["coordinates"])


def _geometry(name):
    [row] = streets.with_notice_streets({"title": "Висаитовский район: ул. " + name})["streets"]
    return row["geometry"]


def test_unresolved_ranges_cannot_fall_back_to_whole_street():
    for detail in ("между 6 и 12 линиями", "между 6 и 6 линиями", "между 6 и 8 линиями кроме дома 14", "дом 14"):
        [row] = streets.with_notice_streets({"title": f"Грозный: ул. Нефтяная ({detail})"})["streets"]
        assert row["restricted"] and "geometry" not in row and "sectionGeometry" not in row


def test_verified_fragments_are_scoped_to_one_district_and_exactly_two_components():
    record = {"name": "Шефская улица", "districtId": "visaitovsky", "lines": [LINE]}
    other = {**record, "districtId": "akhmatovsky"}
    index = streets._index_streets([record, record, record, other, other])
    assert len(index["visaitovsky", "street", "шефская"]) == 3
    assert len(index["akhmatovsky", "street", "шефская"]) == 2


@pytest.mark.parametrize("title", [
    "Грозный: ул. Халапова",
    "Грозный: ул. Халапова, ул. Шефская, ул. Бородина",
    "Грозный: пер. Халапова, ул. Ярославская, ул. Эпроновская",
    "Грозный: ул. Халапова, ул. Х.Кааева, ул. Хасана Кааева",
    "Грозный: ул. Халапова, ул. Ярославская, ул. Эпроновская, ул. Гикало",
    "Грозный: ул. Вахи Алиева, ул. Шефская, ул. Бородина",
    "Грозный: ул. Вахи Алиева, ул. 11 линия, ул. Кочумарова",
    "Грозный: ул. Вахи Алиева, ул. Халапова, ул. 11 линия",
    "Грозный: ул. Вахи Алиева, ул. 11 линия, ул. Халаповых, ул. Гикало",
    "Грозный: ул. Вахи Алиева, д. 4, ул. 11 линия, ул. Халаповых",
    "Грозный: ул. Халапова (частично), ул. Ярославская, ул. Эпроновская",
    "Висаитовский район: ул. Вахи Алиева, ул. 10 линия, кроме ул. 11 линия",
    "Грозный: ул. Вахи Алиева, ул. 11 линия, ул. Халаповых, ул. Кайсарова",
])
def test_context_does_not_override_restrictions_or_ambiguous_evidence(title):
    row = streets.with_notice_streets({"title": title})["streets"][0]
    assert not {"geometry", "estimatedGeometry", "sectionGeometry", "mapLabel"} & row.keys()


def test_neighbor_matching_is_order_independent_and_works_with_official_names():
    for title in (
        "Грозный: ул. Вахи Алиева, ул. 11 линия, ул. Халапова, ул. Шефская, ул. Ярославская",
        "Грозный: ул. Кочумарова, ул. Халаповых, ул. Вахи Алиева",
    ):
        rows = streets.with_notice_streets({"title": title})["streets"]
        [estimate] = [s for s in rows if s.get("estimatedGeometry")]
        assert estimate["name"] == "Вахи Алиева" and estimate["estimatedGeometry"]["type"] == "MultiLineString"


def test_one_junction_cannot_support_an_estimate_and_estimates_cannot_support_each_other(monkeypatch):
    a, b, c = [45.61, 43.30], [45.62, 43.31], [45.63, 43.32]
    elsewhere = [[45.64, 43.33], [45.65, 43.34]]
    records = [
        {"name": "улица " + name, "districtId": "visaitovsky", "lines": [line]}
        for name, line in (
            ("Кочумарова", [a, b]), ("Халаповых", [a, c]),
            ("Вахи Алиева", [a, LINE[0]]), ("Вахи Алиева", elsewhere),
            ("Бородина", [b, c, LINE[0]]), ("Бородина", elsewhere),
        )
    ]
    index = streets._index_streets(records)
    monkeypatch.setattr(streets, "_street_index", lambda: index)
    title = "Висаитовский район: ул. Бородина, ул. Вахи Алиева, ул. Кочумарова, ул. Халаповых"
    first, second, *_ = streets.with_notice_streets({"title": title})["streets"]
    assert first["estimatedGeometry"]["coordinates"] == [[b, c, LINE[0]]]
    assert not {"geometry", "estimatedGeometry"} & second.keys()
