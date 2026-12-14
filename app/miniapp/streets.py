import json
import re
from collections import defaultdict
from dataclasses import dataclass, replace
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
    """Keep distinct roads available for intersection checks, even for identical names."""
    components = defaultdict(list)
    for record in records:
        if parts := street_parts(record["name"]):
            components[(record["districtId"], *parts)].append(record["lines"])

    for key, groups in components.items():
        district, kind, name = key
        if district == "visaitovsky" and kind == "street" and name in _VERIFIED_PAIRS and len(groups) == 2:
            # Keep disconnected lines separate; never draw across the gap.
            components[key] = [groups[0] + groups[1]]
    return dict(components)


@cache
def _street_index() -> dict:
    catalog = files("app").joinpath("data/grozny_streets.json")
    with catalog.open(encoding="utf-8") as source:
        return _index_streets(json.load(source)["streets"])


def _vertices(lines: list) -> set[tuple]:
    return {tuple(point) for line in lines for point in line}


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
        crossings = _street_index().get((district_id, "street", matches[0].bare_name), [])
        if len(crossings) != 1:
            return None
        points = _vertices(crossings[0])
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
    estimated_lines: list | None = None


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
    if len(index[key]) != 1:
        return StreetLocation(candidates, reason="Несколько раздельных участков с одним названием")
    [lines] = index[key]
    if street["restricted"]:
        detail = street.get("detail", "")
        lines = _between_lines(lines, district, detail)
        if not lines:
            return StreetLocation(candidates, reason=f"Границы участка не определены ({detail})")
    return StreetLocation(candidates, lines)


def _unique_crossing_road(record: StreetRecord, neighbors: dict[StreetRecord, set]) -> list | None:
    """Two distinct roads must meet one component at different vertices. Any rival hit vetoes it."""
    groups = _street_index().get((record.district_id, record.kind, record.bare_name), [])
    result = None
    for lines in groups:
        points = _vertices(lines)
        hits = [hit for other, vertices in neighbors.items() if other != record and (hit := points & vertices)]
        if not hits:
            continue
        if result is not None or len(lines) != 1 or len(hits) < 2 or len(set.union(*hits)) < 2:
            return None
        result = lines
    return result


def locate_notice_streets(title: str) -> list[tuple[dict, StreetLocation]]:
    """Use only confirmed crossings within this notice. Never feed an estimate into another match."""
    matches = [(s, locate_street(s)) for s in parse_notice_streets(title, include_aliases=True)]
    neighbors = {}
    for _, loc in matches:
        if loc.lines and loc.candidates:
            neighbors.setdefault(loc.candidates[0], set()).update(_vertices(loc.lines))
    districts = {record.district_id for record in neighbors}
    districts.update(s["districtId"] for s, _ in matches if s["districtId"])
    if len(neighbors) < 2 or len(districts) != 1:
        return matches
    [district] = districts

    # The publisher used "Халапова" near the former 10th line (precinct 422).
    # This spelling is local to the map, never a global alias for notifications.
    for i, (street, loc) in enumerate(matches):
        if loc.candidates or street["restricted"] or street.get("aliases"):
            continue
        if (district, street["kind"], street_name_key(street["name"])) != ("visaitovsky", "street", "халапова"):
            continue
        records = reference_registry().find_streets("street", "халаповых", district)
        if len(records) == 1 and (lines := _unique_crossing_road(records[0], neighbors)):
            street["mapLabel"] = "ул. Халаповых"
            matches[i] = (street, StreetLocation(records, lines))
            neighbors[records[0]] = _vertices(lines)

    for i, (street, loc) in enumerate(matches):
        if loc.lines or street["restricted"] or street.get("aliases"):
            continue
        local = [record for record in loc.candidates if record.district_id == district]
        if len(local) == 1 and (lines := _unique_crossing_road(local[0], neighbors)):
            matches[i] = (street, replace(loc, estimated_lines=lines))
    return matches


def with_notice_streets(row: dict) -> dict:
    if "streets" in row:
        return row
    matches = locate_notice_streets(row["title"])
    if not matches:
        return row
    for street, location in matches:
        street.pop("aliases", None)
        if location.estimated_lines:
            street["estimatedGeometry"] = {"type": "MultiLineString", "coordinates": location.estimated_lines}
        if location.lines:
            field = "sectionGeometry" if street["restricted"] else "geometry"
            street[field] = {"type": "MultiLineString", "coordinates": location.lines}
            if location.candidates and location.candidates[0].bare_name != street_name_key(street["name"]):
                street["catalogName"] = location.candidates[0].bare_name
    return {**row, "streets": [street for street, _ in matches]}
