from pathlib import Path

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
