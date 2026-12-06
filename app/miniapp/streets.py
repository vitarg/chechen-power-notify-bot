import json
import re
import unicodedata
from functools import cache
from importlib.resources import files

from app.sources.notice_streets import parse_notice_streets
from app.subscriptions.reference import reference_registry

_KINDS = {
    "улица": "street", "переулок": "lane", "проспект": "avenue",
    "бульвар": "boulevard", "шоссе": "highway", "проезд": "passage",
}
_ROAD_TYPE = re.compile(r"\b(" + "|".join(_KINDS) + r")\b")
_DASHES = str.maketrans({dash: "-" for dash in "‐‑‒–—"})


def _name_key(name: str) -> str:
    name = unicodedata.normalize("NFC", name).casefold().replace("ё", "е").translate(_DASHES)
    return " ".join(re.sub(r"\b([а-я])\.\s*(?=[а-я])", r"\1. ", name).split())


def _index_streets(records: list[dict]) -> dict:
    index = {}
    for record in records:
        name = _name_key(record["name"])
        types = list(_ROAD_TYPE.finditer(name))
        if len(types) != 1:
            continue
        marker = types[0]
        bare_name = " ".join((name[:marker.start()] + " " + name[marker.end():]).split())
        key = (record["districtId"], _KINDS[marker[0]], bare_name)
        # Separate, identically named roads in one district cannot be distinguished by the notice.
        index[key] = None if key in index else record["lines"]
    return index


@cache
def _street_index() -> dict:
    catalog = files("app").joinpath("data/grozny_streets.json")
    with catalog.open(encoding="utf-8") as source:
        return _index_streets(json.load(source)["streets"])


def with_notice_streets(row: dict) -> dict:
    if "streets" in row:
        return row
    streets = parse_notice_streets(row["title"], include_aliases=True)
    if not streets:
        return row
    for street in streets:
        aliases = street.pop("aliases", ())
        if street["restricted"]:
            continue
        key = (street["districtId"], street["kind"], _name_key(street["name"]))
        if not street["districtId"]:
            lookup = reference_registry().streets_by_kind_and_name
            candidates = {
                (record.district_id, record.kind, record.bare_name)
                for name in (street["name"], *aliases)
                for record in lookup.get((street["kind"], _name_key(name)), ())
            }
            if len(candidates) != 1:
                continue
            key, = candidates
        lines = _street_index().get(key)
        if lines:
            street["geometry"] = {"type": "MultiLineString", "coordinates": lines}
    return {**row, "streets": streets}
