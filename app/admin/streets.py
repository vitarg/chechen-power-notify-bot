"""Review only. Spelling and district suggestions never determine geometry or subscriptions."""

import re
from datetime import date
from difflib import get_close_matches

from app.miniapp.snapshot import validated_source_url
from app.miniapp.streets import StreetLocation, locate_notice_streets
from app.subscriptions.reference import reference_registry, street_name_key

_TYPES = {
    "street": "ул.", "lane": "пер.", "avenue": "просп.", "highway": "ш.", "boulevard": "б-р", "passage": "проезд",
}


def _suggestion(street: dict, location: StreetLocation, neighbor_district: str | None) -> str | None:
    registry = reference_registry()
    kind, name = street["kind"], street_name_key(street["name"])
    district = street["districtId"] or neighbor_district
    records = registry.find_streets(kind, name)
    if location.candidates:
        if not neighbor_district or len(location.candidates) == 1:
            return None
        records = tuple(c for c in location.candidates if c.district_id == neighbor_district)
    elif not records and len(name) >= 5:
        # A nearby spelling is useful for review, but never substitute a different numbered lane.
        numbers = re.findall(r"\d+", name)
        choices = {
            record.bare_name for record in registry.streets
            if record.kind == kind and (not district or record.district_id == district)
            and record.bare_name.startswith(name[:2]) and re.findall(r"\d+", record.bare_name) == numbers
        }
        closest = get_close_matches(name, choices, n=2, cutoff=0.82)
        if len(closest) == 1:
            records = registry.find_streets(kind, closest[0], district)
    return records[0].display_name if len(records) == 1 else None


def unmatched_streets(rows: list[tuple[date, str, str]]) -> list[dict]:
    """Count once per segment and street, keeping the latest example and its context."""
    registry = reference_registry()
    items = {}
    for day, title, source in rows:
        matches = locate_notice_streets(title)
        neighbors = {loc.candidates[0] for _, loc in matches if len(loc.candidates) == 1 and loc.lines}
        districts = {record.district_id for record in neighbors}
        hint = next(iter(districts)) if len(neighbors) >= 2 and len(districts) == 1 else None
        seen = set()
        for street, location in matches:
            if not location.reason:
                continue
            district_id = street["districtId"]
            key = (district_id, street["kind"], street_name_key(street["name"]))
            if key in seen:
                continue
            seen.add(key)
            if key in items:
                items[key]["count"] += 1
                continue
            district = registry.districts_by_id.get(district_id)
            reason = location.reason
            if location.estimated_lines:
                reason += ". На карте показан предполагаемый участок"
            items[key] = {
                "name": f"{_TYPES[street['kind']]} {street['name']}",
                "district": district.name if district else None,
                "reason": reason,
                "suggestion": _suggestion(street, location, hint),
                "count": 1,
                "lastDate": day.isoformat(),
                "sourceUrl": validated_source_url(source),
            }
    return sorted(items.values(), key=lambda item: (item["lastDate"], item["count"]), reverse=True)
