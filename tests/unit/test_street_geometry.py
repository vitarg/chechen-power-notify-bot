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
