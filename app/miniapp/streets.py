import json
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from app.sources.notice_streets import parse_notice_streets
from app.subscriptions.reference import StreetRecord, reference_registry, street_name_key, street_parts

# Two OSM components per street in the Visaitovsky district. Each is a single
# named road in the Grozny register (№ 742, 1098, 1285, 1291, 1296, 1298, 1311).
# The address ranges on either side are listed in precincts 421, 422, 424, 502:
# https://grozmer.ru/objavlenija/spisok-izbiratelnyh-uchastkov-s-ukazanie.html
_VERIFIED_PAIRS = {
    "хасана кааева", "салтыкова-щедрина", "шефская", "щербакова",
    "энтузиастов", "эпроновская", "ярославская",
}
_BETWEEN_LINES = re.compile(r"между (\d+)(?:-й)? и (\d+)(?:-й)? линиями", re.I)


def _index_streets(records: list[dict]) -> dict:
    components = defaultdict(list)
    for record in records:
        if parts := street_parts(record["name"]):
            components[(record["districtId"], *parts)].append(record["lines"])

    index = {}
    for key, groups in components.items():
        district, kind, name = key
        if len(groups) == 1:
            index[key] = groups[0]
        elif district == "visaitovsky" and kind == "street" and name in _VERIFIED_PAIRS and len(groups) == 2:
            # Keep disconnected lines separate; never draw across the gap.
            index[key] = groups[0] + groups[1]
        else:
            index[key] = None
    return index


@cache
def _street_index() -> dict:
    catalog = files("app").joinpath("data/grozny_streets.json")
    with catalog.open(encoding="utf-8") as source:
        return _index_streets(json.load(source)["streets"])


def _between_lines(lines: list, district_id: str, detail: str) -> list | None:
    """Clip to two unique, shared OSM vertices on one continuous road."""
    match = _BETWEEN_LINES.fullmatch(detail)
    if not match or len(lines) != 1:
        return None
    road = lines[0]
    bounds = []
    for number in match.groups():
        matches = reference_registry().find_streets("street", f"{number} линия", district_id)
        if len(matches) != 1:
            return None
        crossing = _street_index().get((district_id, "street", matches[0].bare_name))
        if not crossing:
            return None
        points = {tuple(point) for line in crossing for point in line}
        positions = [i for i, point in enumerate(road) if tuple(point) in points]
        if len(positions) != 1:
            return None
        bounds.append(positions[0])
    start, end = sorted(bounds)
    if start == end:
        return None
    return [road[start:end + 1]]


@dataclass(frozen=True)
class StreetLocation:
    candidates: tuple[StreetRecord, ...]
    lines: list | None = None
    reason: str | None = None


def locate_street(street: dict) -> StreetLocation:
    """Use the same decision for the map and the admin review queue."""
    district, kind = street["districtId"], street["kind"]
    registry = reference_registry()
    candidates = tuple(dict.fromkeys(
        record
        for name in (street["name"], *street.get("aliases", ()))
        for record in registry.find_streets(kind, name, district)
    ))
    if len(candidates) > 1:
        if len({c.district_id for c in candidates}) > 1:
            return StreetLocation(candidates, reason="Название встречается в нескольких районах")
        return StreetLocation(candidates, reason="Несколько совпадений в одном районе")
    if candidates:
        record = candidates[0]
        district, name = record.district_id, record.bare_name
    else:
        name = street_name_key(street["name"])
    index = _street_index()
    key = (district, kind, name)
    if key not in index:
        if candidates:
            return StreetLocation(candidates, reason="В справочнике нет координат")
        if district and registry.find_streets(kind, street["name"]):
            return StreetLocation(candidates, reason="Название найдено в другом районе")
        return StreetLocation(candidates, reason="Нет точного совпадения в справочнике")
    lines = index[key]
    if not lines:
        return StreetLocation(candidates, reason="Несколько раздельных участков с одним названием")
    if street["restricted"]:
        detail = street.get("detail", "")
        lines = _between_lines(lines, district, detail)
        if not lines:
            return StreetLocation(candidates, reason=f"Границы участка не определены ({detail})")
    return StreetLocation(candidates, lines)


def with_notice_streets(row: dict) -> dict:
    if "streets" in row:
        return row
    streets = parse_notice_streets(row["title"], include_aliases=True)
    if not streets:
        return row
    for street in streets:
        location = locate_street(street)
        street.pop("aliases", None)
        if location.lines:
            field = "sectionGeometry" if street["restricted"] else "geometry"
            street[field] = {"type": "MultiLineString", "coordinates": location.lines}
            if location.candidates and location.candidates[0].bare_name != street_name_key(street["name"]):
                street["catalogName"] = location.candidates[0].bare_name
    return {**row, "streets": streets}
