from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from app.utils.text import comparable_name

DISTRICT_PREFIX = "district:"
DISTRICT_FULL_PREFIX = "district_full:"
PLACE_PREFIX = "place:"
STREET_PREFIX = "street:"

_ROAD_KINDS = {
    "улица": "street",
    "переулок": "lane",
    "проспект": "avenue",
    "бульвар": "boulevard",
    "шоссе": "highway",
    "проезд": "passage",
}
_ROAD_TYPE_RE = re.compile(r"\b(" + "|".join(_ROAD_KINDS) + r")\b")
# Verified names in Grozny's street register (city council decision № 16, 2017)
# and the city precinct boundaries, sections 421, 422, 425 and 502:
# https://grozmer.ru/objavlenija/spisok-izbiratelnyh-uchastkov-s-ukazanie.html
_STREET_ALIASES = {
    "street:visaitovsky:street:а. д. дукуева": ("дукуева", "шахтеров"),
    "street:visaitovsky:street:тепсаева": ("арбатская",),
    "street:visaitovsky:street:хасана кааева": ("х. кааева", "х. ш. кааева", "ялтинская"),
    "street:visaitovsky:street:дангиреева": ("6 линия", "6-я линия"),
    "street:visaitovsky:street:завгаева": ("7 линия", "7-я линия"),
    "street:visaitovsky:street:эсмурзаева": ("8 линия", "8-я линия"),
    "street:visaitovsky:street:джабраилова": ("9 линия", "9-я линия"),
    "street:visaitovsky:street:халаповых": ("10 линия", "10-я линия", "м. и в. халаповых"),
    "street:visaitovsky:street:кочумарова": ("11 линия", "11-я линия"),
    "street:visaitovsky:street:гисаева": ("12 линия", "12-я линия"),
    "street:visaitovsky:street:а. м. кайсарова": ("13 линия", "13-я линия", "кайсарова"),
}
_DASHES = str.maketrans({dash: "-" for dash in "‐‑‒–—"})
_DISTRICT_SUFFIX_RE = re.compile(r"\s+(?:муниципальн[а-я]+\s+)?(?:район|р-н)(?:а|е|ов|ах|ы)?$", re.IGNORECASE)
_URBAN_OKRUG_RE = re.compile(r"^городской\s+округ\s+", re.IGNORECASE)
_DISTRICT_SHORT_RE = re.compile(r"\s+район$", re.IGNORECASE)


def street_name_key(name: str) -> str:
    folded = unicodedata.normalize("NFC", name).casefold().replace("ё", "е").translate(_DASHES)
    return " ".join(re.sub(r"\b([а-я])\.\s*(?=[а-я])", r"\1. ", folded).split())


def street_parts(name: str) -> tuple[str, str] | None:
    folded = street_name_key(name)
    types = list(_ROAD_TYPE_RE.finditer(folded))
    if len(types) != 1:
        return None
    marker = types[0]
    bare_name = " ".join((folded[:marker.start()] + " " + folded[marker.end():]).split())
    return (_ROAD_KINDS[marker[0]], bare_name) if bare_name else None


def place_fold(text: str) -> str:
    folded = unicodedata.normalize("NFC", text).casefold().replace("ё", "е").translate(_DASHES)
    folded = re.sub(r"\s*-\s*", "-", folded)
    return " ".join(folded.split()).strip()


def district_slug(district_name: str | None) -> str | None:
    if not district_name:
        return None
    text = place_fold(district_name)
    text = _URBAN_OKRUG_RE.sub("", text)
    text = _DISTRICT_SUFFIX_RE.sub("", text)
    return text.strip() or None


def district_stem(district_name: str) -> str:
    text = _DISTRICT_SUFFIX_RE.sub("", place_fold(district_name))
    return re.sub(r"(?:ий|ый|ой|ого|ом|ему|ому)$", "", text).strip()


def district_term(district_id: str) -> str:
    return f"{DISTRICT_PREFIX}{district_id}"


def district_full_term(district_id: str) -> str:
    return f"{DISTRICT_FULL_PREFIX}{district_id}"


def district_term_for_mode(district_id: str, mode: str) -> str:
    return district_full_term(district_id) if mode == "full" else district_term(district_id)


def homonym_place_term(slug: str, plain_name: str) -> str:
    return f"{PLACE_PREFIX}{slug}:{plain_name}"


def street_term(district_id: str, kind: str, bare_name: str) -> str:
    return f"{STREET_PREFIX}{district_id}:{kind}:{bare_name}"


def parse_street_term(normalized_name: str) -> tuple[str, str, str] | None:
    if not normalized_name.startswith(STREET_PREFIX):
        return None
    parts = normalized_name.split(":", 3)
    if len(parts) != 4 or not all(parts[1:]):
        return None
    return parts[1], parts[2], parts[3]


def parse_district_term(normalized_name: str) -> str | None:
    if normalized_name.startswith(DISTRICT_FULL_PREFIX):
        value = normalized_name[len(DISTRICT_FULL_PREFIX) :].strip()
        return value or None
    if normalized_name.startswith(DISTRICT_PREFIX):
        value = normalized_name[len(DISTRICT_PREFIX) :].strip()
        return value or None
    return None


def district_subscription_mode(normalized_name: str) -> str | None:
    if normalized_name.startswith(DISTRICT_FULL_PREFIX) and normalized_name[len(DISTRICT_FULL_PREFIX) :].strip():
        return "full"
    if normalized_name.startswith(DISTRICT_PREFIX) and normalized_name[len(DISTRICT_PREFIX) :].strip():
        return "all"
    return None


def canonical_subscription_term(normalized_name: str) -> str:
    if district_id := parse_district_term(normalized_name):
        return district_term(district_id)
    return normalized_name


def district_equivalent_terms(normalized_name: str) -> tuple[str, ...]:
    if district_id := parse_district_term(normalized_name):
        return (district_term(district_id), district_full_term(district_id))
    return (normalized_name,)


def subscription_kind(normalized_name: str) -> str:
    if normalized_name.startswith((DISTRICT_PREFIX, DISTRICT_FULL_PREFIX)):
        return "district"
    if normalized_name.startswith(STREET_PREFIX):
        return "street"
    if normalized_name.startswith(PLACE_PREFIX):
        return "settlement"
    if normalized_name in reference_registry().settlements_by_term:
        return "settlement"
    return "zone"


@dataclass(frozen=True)
class DistrictRecord:
    id: str
    name: str
    scope: str  # "city" | "municipal"
    normalized_name: str
    subtitle: str

    @property
    def display_name(self) -> str:
        return self.name


@dataclass(frozen=True)
class SettlementRecord:
    name: str
    display_name: str
    normalized_name: str
    plain_name: str
    kind: str
    district: str | None
    district_slug: str | None
    district_stem: str | None
    subtitle: str | None
    aliases: tuple[str, ...]
    is_homonym: bool


@dataclass(frozen=True)
class StreetRecord:
    name: str
    display_name: str
    normalized_name: str
    district_id: str
    district_name: str
    kind: str
    bare_name: str
    subtitle: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReferenceRegistry:
    districts: tuple[DistrictRecord, ...]
    districts_by_id: Mapping[str, DistrictRecord]
    districts_by_term: Mapping[str, DistrictRecord]
    city_district_ids: frozenset[str]
    settlements: tuple[SettlementRecord, ...]
    settlements_by_term: Mapping[str, SettlementRecord]
    settlements_by_alias: Mapping[str, tuple[SettlementRecord, ...]]
    unambiguous_settlement_terms: frozenset[str]
    streets: tuple[StreetRecord, ...]
    streets_by_term: Mapping[str, StreetRecord]
    streets_by_kind_and_name: Mapping[tuple[str, str], tuple[StreetRecord, ...]]

    def find_streets(self, kind: str, name: str, district_id: str | None = None) -> tuple[StreetRecord, ...]:
        records = self.streets_by_kind_and_name.get((kind, street_name_key(name)), ())
        if not district_id:
            return records
        return tuple(record for record in records if record.district_id == district_id)

    def notice_streets(self, street: dict) -> tuple[StreetRecord, ...]:
        """Only unambiguous records, once per street even if the notice gives both names."""
        records = []
        for name in (street["name"], *street.get("aliases", ())):
            matches = self.find_streets(street["kind"], name, street["districtId"])
            if len(matches) == 1 and matches[0] not in records:
                records.append(matches[0])
        return tuple(records)


def _short_district(name: str) -> str:
    return _DISTRICT_SHORT_RE.sub(" р-н", name)


@cache
def reference_registry() -> ReferenceRegistry:
    data_dir = files("app").joinpath("data")
    places_data = json.loads(data_dir.joinpath("places.json").read_text(encoding="utf-8"))
    streets_data = json.loads(data_dir.joinpath("grozny_streets.json").read_text(encoding="utf-8"))

    districts: list[DistrictRecord] = []
    for item in places_data["cityDistricts"]:
        districts.append(
            DistrictRecord(
                id=item["id"],
                name=item["name"],
                scope="city",
                normalized_name=district_term(item["id"]),
                subtitle="Грозный",
            )
        )
    for item in places_data["municipalDistricts"]:
        districts.append(
            DistrictRecord(
                id=item["id"],
                name=item["name"],
                scope="municipal",
                normalized_name=district_term(item["id"]),
                subtitle="Муниципальный район",
            )
        )
    districts.sort(key=lambda item: (item.scope != "city", item.name.casefold()))
    districts_by_id = {item.id: item for item in districts}
    districts_by_term = {item.normalized_name: item for item in districts}
    city_district_ids = frozenset(item.id for item in districts if item.scope == "city")

    raw_settlements = places_data["settlements"]
    plain_counts = Counter(
        plain
        for item in raw_settlements
        if (plain := comparable_name(item["name"])) is not None
    )

    settlements: list[SettlementRecord] = []
    seen_settlement_terms: set[str] = set()
    by_alias_tmp: dict[str, list[SettlementRecord]] = defaultdict(list)
    by_comparable_tmp: dict[str, set[str]] = defaultdict(set)

    for item in raw_settlements:
        name = item["name"].strip()
        plain = comparable_name(name)
        if not plain:
            continue
        district = item.get("district")
        slug = district_slug(district)
        stem = district_stem(district) if district else None
        is_homonym = plain_counts[plain] > 1
        if is_homonym and slug:
            norm = homonym_place_term(slug, plain)
            display_name = f"{name} ({district})"
            subtitle = None
        else:
            norm = plain
            display_name = name
            subtitle = "Грозный" if district == "городской округ Грозный" else district
        if norm in seen_settlement_terms:
            continue
        seen_settlement_terms.add(norm)
        aliases = tuple(
            dict.fromkeys(
                alias.strip()
                for alias in item.get("aliases", ())
                if isinstance(alias, str) and alias.strip() and place_fold(alias) != place_fold(name)
            )
        )
        record = SettlementRecord(
            name=name,
            display_name=display_name,
            normalized_name=norm,
            plain_name=plain,
            kind=item.get("kind", "village"),
            district=district,
            district_slug=slug,
            district_stem=stem,
            subtitle=subtitle,
            aliases=aliases,
            is_homonym=is_homonym,
        )
        settlements.append(record)
        for alias in (name, *aliases):
            folded = place_fold(alias)
            if folded and record not in by_alias_tmp[folded]:
                by_alias_tmp[folded].append(record)
            comp = comparable_name(alias)
            if comp:
                by_comparable_tmp[comp].add(norm)

    settlements.sort(key=lambda item: (item.display_name.casefold(), item.normalized_name))
    settlements_by_term = {item.normalized_name: item for item in settlements}
    settlements_by_alias = {key: tuple(value) for key, value in by_alias_tmp.items()}
    unambiguous_settlement_terms = frozenset(
        comp for comp, targets in by_comparable_tmp.items() if len(targets) == 1
    )

    streets: list[StreetRecord] = []
    streets_by_term: dict[str, StreetRecord] = {}
    streets_by_kind_and_name_tmp: dict[tuple[str, str], list[StreetRecord]] = defaultdict(list)

    # Additional names explicitly listed under Висаитовский район by Чеченэнерго:
    # https://chechenenergo.ru/event/ogranicheniya-03-12-2026/
    notice_names = (
        "улица Ключевая", "улица Библиотечная", "улица Автоматчиков",
        "улица Шаптукаева", "улица Изумрудная", "улица Отрадная", "улица Прохладная",
        "улица Радиальная", "улица Эльзы Кунгаевой",
        *(f"{n}-й переулок Автоматчиков" for n in range(1, 5)),
    )
    notice_streets = ({"name": name, "districtId": "visaitovsky"} for name in notice_names)
    for raw in (*streets_data["streets"], *notice_streets):
        district_id = raw.get("districtId")
        district_record = districts_by_id.get(district_id)
        if district_record is None or district_record.scope != "city":
            continue
        name = raw["name"].strip()
        parts = street_parts(name)
        if not parts:
            continue
        kind, bare_name = parts
        norm = street_term(district_id, kind, bare_name)
        if norm in streets_by_term:
            continue
        record = StreetRecord(
            name=name,
            display_name=f"{name} · {_short_district(district_record.name)}",
            normalized_name=norm,
            district_id=district_id,
            district_name=district_record.name,
            kind=kind,
            bare_name=bare_name,
            subtitle="Грозный",
            aliases=_STREET_ALIASES.get(norm, ()),
        )
        streets.append(record)
        streets_by_term[norm] = record
        for variant in (bare_name, *record.aliases):
            streets_by_kind_and_name_tmp[(kind, variant)].append(record)

    streets.sort(key=lambda item: (item.bare_name, item.district_name.casefold(), item.kind))
    streets_by_kind_and_name = {
        key: tuple(value) for key, value in streets_by_kind_and_name_tmp.items()
    }

    return ReferenceRegistry(
        districts=tuple(districts),
        districts_by_id=districts_by_id,
        districts_by_term=districts_by_term,
        city_district_ids=city_district_ids,
        settlements=tuple(settlements),
        settlements_by_term=settlements_by_term,
        settlements_by_alias=settlements_by_alias,
        unambiguous_settlement_terms=unambiguous_settlement_terms,
        streets=tuple(streets),
        streets_by_term=streets_by_term,
        streets_by_kind_and_name=streets_by_kind_and_name,
    )
