from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, time
from hashlib import sha256
from typing import Any

from app.domain import ParsedOutageSegment
from app.sources.chechenenergo import is_valid_landmark
from app.sources.district_coverage import district_coverage
from app.sources.notice_streets import parse_notice_streets
from app.subscriptions.places import match_notice_places
from app.subscriptions.reference import (
    reference_registry,
    street_name_key,
    street_term,
    subscription_kind,
)
from app.subscriptions.zones import normalize_zone_term, segment_subscription_match

_SEARCH_SEP_RE = re.compile(r"[\s-]+")
_RAW_SETTLEMENT_PREFIX_RE = re.compile(r"^(?:ст|х)\.\s*(.+)$")
_CARD_MAX_STREETS = 8
_KIND_ORDER = {"district": 0, "settlement": 1, "zone": 1, "street": 2}


@dataclass(frozen=True)
class ZonePublicationExample:
    event_date: date
    starts_at: time
    ends_at: time | None
    raw_zone: str
    duration_text: str | None = None

    def to_payload(self) -> dict[str, str | None]:
        return {
            "event_date": self.event_date.isoformat(),
            "starts_at": self.starts_at.isoformat(),
            "ends_at": self.ends_at.isoformat() if self.ends_at else None,
            "duration_text": self.duration_text,
            "raw_zone": self.raw_zone,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> ZonePublicationExample:
        return cls(
            event_date=date.fromisoformat(str(payload["event_date"])),
            starts_at=time.fromisoformat(str(payload["starts_at"])),
            ends_at=time.fromisoformat(str(payload["ends_at"])) if payload["ends_at"] else None,
            duration_text=payload.get("duration_text"),
            raw_zone=str(payload["raw_zone"]),
        )


@dataclass(frozen=True)
class ZoneCatalogEntry:
    display_name: str
    normalized_name: str
    last_mentioned_on: date | None = None
    example: ZonePublicationExample | None = None
    kind: str = "zone"
    subtitle: str | None = None
    aliases: tuple[str, ...] = ()
    map_id: str | None = None
    group_id: str | None = None

    @property
    def selection_key(self) -> str:
        return zone_selection_key(self.normalized_name)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "display_name": self.display_name,
            "normalized_name": self.normalized_name,
            "kind": self.kind,
            "last_mentioned_on": self.last_mentioned_on.isoformat() if self.last_mentioned_on else None,
            "example": self.example.to_payload() if self.example else None,
        }
        if self.subtitle:
            payload["subtitle"] = self.subtitle
        if self.aliases:
            payload["aliases"] = list(self.aliases)
        if self.map_id:
            payload["map_id"] = self.map_id
        if self.group_id:
            payload["group_id"] = self.group_id
        return payload

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> ZoneCatalogEntry:
        raw_date = payload.get("last_mentioned_on")
        raw_example = payload.get("example")
        normalized_name = str(payload["normalized_name"])
        raw_aliases = payload.get("aliases") or ()
        return cls(
            display_name=str(payload["display_name"]),
            normalized_name=normalized_name,
            last_mentioned_on=date.fromisoformat(str(raw_date)) if raw_date else None,
            example=ZonePublicationExample.from_payload(raw_example) if raw_example else None,
            kind=str(payload.get("kind") or subscription_kind(normalized_name)),
            subtitle=str(payload["subtitle"]) if payload.get("subtitle") else None,
            aliases=tuple(str(item) for item in raw_aliases if item),
            map_id=str(payload["map_id"]) if payload.get("map_id") else None,
            group_id=str(payload["group_id"]) if payload.get("group_id") else None,
        )


@dataclass(frozen=True)
class ZoneTerritory:
    id: str
    name: str
    kind: str  # "city" | "municipal"
    settlement_count: int
    district_count: int = 0
    street_count: int = 0


@dataclass(frozen=True)
class ZoneSearchResult:
    normalized_query: str | None
    entries: tuple[ZoneCatalogEntry, ...]


class ZoneCatalog:
    """Каталог доступных для подписки зон, районов, населённых пунктов и улиц Грозного."""

    def __init__(self, entries: Iterable[ZoneCatalogEntry]) -> None:
        self._entries = tuple(sorted(entries, key=_catalog_sort_key))
        self._by_selection_key = {entry.selection_key: entry for entry in self._entries}

    @property
    def entries(self) -> tuple[ZoneCatalogEntry, ...]:
        return self._entries

    @classmethod
    def from_segments(cls, segments: Iterable[ParsedOutageSegment]) -> ZoneCatalog:
        """Собирает каталог только из явно опубликованных ``locality`` и ``landmarks``."""
        latest_by_term: dict[str, ZoneCatalogEntry] = {}
        for segment in segments:
            example = _segment_example(segment)
            for value in (segment.locality, *segment.landmarks):
                normalized_name = normalize_zone_term(value)
                if normalized_name is None:
                    continue
                candidate = ZoneCatalogEntry(
                    display_name=value.strip(),
                    normalized_name=normalized_name,
                    last_mentioned_on=segment.event_date,
                    example=example,
                    kind=subscription_kind(normalized_name),
                )
                current = latest_by_term.get(normalized_name)
                if current is None or _is_newer_example(candidate.example, current.example):
                    latest_by_term[normalized_name] = candidate
        return cls(latest_by_term.values())

    @classmethod
    def with_reference(cls, segments: Iterable[ParsedOutageSegment] = ()) -> ZoneCatalog:
        """Объединяет постоянный справочник мест с живыми примерами из публикаций."""
        registry = reference_registry()
        latest_examples: dict[str, ZonePublicationExample] = {}
        raw_labels: dict[str, str] = {}

        for segment in segments:
            example = _segment_example(segment)
            match = segment_subscription_match(segment)
            for term in match.exact_terms:
                current = latest_examples.get(term)
                if current is None or _is_newer_example(example, current):
                    latest_examples[term] = example
            for value in (segment.locality, *segment.landmarks):
                term = normalize_zone_term(value)
                if term is not None and term not in raw_labels:
                    raw_labels[term] = value.strip()

        entries_by_term: dict[str, ZoneCatalogEntry] = {}

        for district in registry.districts:
            example = latest_examples.get(district.normalized_name)
            entries_by_term[district.normalized_name] = ZoneCatalogEntry(
                display_name=district.display_name,
                normalized_name=district.normalized_name,
                last_mentioned_on=example.event_date if example else None,
                example=example,
                kind="district",
                subtitle=district.subtitle,
                map_id=district.id,
                group_id="грозный" if district.scope == "city" else district.id,
            )

        for settlement in registry.settlements:
            example = latest_examples.get(settlement.normalized_name)
            entries_by_term[settlement.normalized_name] = ZoneCatalogEntry(
                display_name=settlement.display_name,
                normalized_name=settlement.normalized_name,
                last_mentioned_on=example.event_date if example else None,
                example=example,
                kind="settlement",
                subtitle=settlement.subtitle,
                aliases=settlement.aliases,
                group_id=settlement.district_slug,
            )

        for street in registry.streets:
            example = latest_examples.get(street.normalized_name)
            entries_by_term[street.normalized_name] = ZoneCatalogEntry(
                display_name=street.display_name,
                normalized_name=street.normalized_name,
                last_mentioned_on=example.event_date if example else None,
                example=example,
                kind="street",
                subtitle=street.subtitle,
                aliases=(street.bare_name,),
                map_id=street.district_id,
                group_id=street.district_id,
            )

        for term, label in raw_labels.items():
            if term in entries_by_term:
                continue
            if _is_covered_by_reference_settlement(term, registry.unambiguous_settlement_terms):
                continue
            if not is_valid_landmark(label, term):
                continue
            example = latest_examples.get(term)
            if example is None:
                continue
            entries_by_term[term] = ZoneCatalogEntry(
                display_name=label,
                normalized_name=term,
                last_mentioned_on=example.event_date,
                example=example,
                kind="zone",
            )

        return cls(entries_by_term.values())

    @classmethod
    def from_payloads(cls, payloads: Iterable[Mapping[str, Any]]) -> ZoneCatalog:
        return cls(ZoneCatalogEntry.from_payload(payload) for payload in payloads)

    def to_payloads(self) -> list[dict[str, Any]]:
        return [entry.to_payload() for entry in self._entries]

    def filter_by_kind(self, kind: str | None) -> tuple[ZoneCatalogEntry, ...]:
        if not kind or kind == "all":
            return self._entries
        if kind == "settlement":
            return tuple(entry for entry in self._entries if entry.kind in {"settlement", "zone"})
        return tuple(entry for entry in self._entries if entry.kind == kind)

    def territories(self) -> tuple[ZoneTerritory, ...]:
        """Возвращает 17 верхнеуровневых территорий (Грозный, округ Аргун, 15 районов)."""
        by_group: dict[str, list[ZoneCatalogEntry]] = {}
        for entry in self._entries:
            if entry.group_id:
                by_group.setdefault(entry.group_id, []).append(entry)

        result: list[ZoneTerritory] = []
        grozny_items = by_group.get("грозный", [])
        if grozny_items:
            city_districts = [item for item in grozny_items if item.kind == "district"]
            suburbs = [
                item
                for item in grozny_items
                if item.kind == "settlement" and item.normalized_name != "грозный"
            ]
            city_district_ids = {d.map_id for d in city_districts}
            street_count = sum(
                1 for item in self._entries if item.kind == "street" and item.group_id in city_district_ids
            )
            result.append(
                ZoneTerritory(
                    id="грозный",
                    name="Грозный",
                    kind="city",
                    settlement_count=len(suburbs),
                    district_count=len(city_districts),
                    street_count=street_count,
                )
            )

        argun_items = [item for item in by_group.get("аргун", []) if item.kind == "settlement"]
        if argun_items:
            result.append(
                ZoneTerritory(
                    id="аргун",
                    name="Городской округ Аргун",
                    kind="city",
                    settlement_count=len(argun_items),
                )
            )

        municipal = [
            entry
            for entry in self._entries
            if entry.kind == "district" and entry.group_id and entry.group_id != "грозный"
        ]
        municipal.sort(key=lambda item: item.display_name.casefold())
        for district in municipal:
            settlements = [
                item for item in by_group.get(district.group_id or "", []) if item.kind == "settlement"
            ]
            result.append(
                ZoneTerritory(
                    id=district.group_id or district.map_id or district.normalized_name,
                    name=district.display_name,
                    kind="municipal",
                    settlement_count=len(settlements),
                )
            )
        return tuple(result)

    def city_districts(self) -> tuple[ZoneCatalogEntry, ...]:
        items = [
            entry
            for entry in self._entries
            if entry.kind == "district" and entry.group_id == "грозный"
        ]
        items.sort(key=lambda item: item.display_name.casefold())
        return tuple(items)

    def entries_for_territory(self, territory_id: str) -> tuple[ZoneCatalogEntry, ...]:
        """Возвращает записи внутри территории: сначала саму территорию/город, затем сёла/пригороды."""
        if territory_id == "грозный":
            city = [e for e in self._entries if e.normalized_name == "грозный"]
            suburbs = [
                e
                for e in self._entries
                if e.group_id == "грозный" and e.kind == "settlement" and e.normalized_name != "грозный"
            ]
            suburbs.sort(key=lambda e: (e.last_mentioned_on is None, e.display_name.casefold()))
            return tuple([*city, *suburbs])

        if territory_id == "аргун":
            argun_city = [e for e in self._entries if e.normalized_name == "аргун"]
            others = [
                e
                for e in self._entries
                if e.group_id == "аргун" and e.kind == "settlement" and e.normalized_name != "аргун"
            ]
            others.sort(key=lambda e: (e.last_mentioned_on is None, e.display_name.casefold()))
            return tuple([*argun_city, *others])

        district_entry = [
            e for e in self._entries if e.kind == "district" and e.group_id == territory_id
        ]
        settlements = [
            e for e in self._entries if e.kind == "settlement" and e.group_id == territory_id
        ]
        settlements.sort(key=lambda e: (e.last_mentioned_on is None, e.display_name.casefold()))
        return tuple([*district_entry, *settlements])

    def entries_for_city_district(self, district_id: str) -> tuple[ZoneCatalogEntry, ...]:
        """Возвращает сам район Грозного и все улицы внутри него."""
        district_entry = [
            e for e in self._entries if e.kind == "district" and e.map_id == district_id
        ]
        streets = [
            e for e in self._entries if e.kind == "street" and e.group_id == district_id
        ]
        streets.sort(key=lambda e: (e.last_mentioned_on is None, e.display_name.casefold()))
        return tuple([*district_entry, *streets])

    def search(self, query: str, *, kind: str | None = None) -> ZoneSearchResult:
        normalized_query = normalize_zone_term(query)
        if normalized_query is None:
            return ZoneSearchResult(normalized_query=None, entries=())
        search_query = _search_key(normalized_query)
        pool = self.filter_by_kind(kind)
        matched: list[tuple[bool, ZoneCatalogEntry]] = []
        for entry in pool:
            haystacks = _entry_search_keys(entry)
            if any(search_query in hay for hay in haystacks):
                is_prefix = any(hay.startswith(search_query) for hay in haystacks)
                matched.append((is_prefix, entry))
        matched.sort(
            key=lambda item: (
                not item[0],
                _KIND_ORDER.get(item[1].kind, 1),
                item[1].last_mentioned_on is None,
                item[1].display_name.casefold(),
                item[1].normalized_name,
            )
        )
        return ZoneSearchResult(
            normalized_query=normalized_query,
            entries=tuple(entry for _, entry in matched),
        )

    def get_by_selection_key(self, selection_key: str) -> ZoneCatalogEntry | None:
        return self._by_selection_key.get(selection_key)


def zone_selection_key(normalized_name: str) -> str:
    return sha256(normalized_name.encode("utf-8")).hexdigest()[:32]


def segment_zone_options(segment: ParsedOutageSegment) -> list[dict[str, str]]:
    """Подбирает подтверждённые зоны для кнопки подписки на карточке объявления."""
    registry = reference_registry()
    options: list[dict[str, str]] = []
    seen_terms: set[str] = set()

    def add_option(term: str, name: str, kind: str) -> None:
        if term in seen_terms:
            return
        seen_terms.add(term)
        options.append({"key": zone_selection_key(term), "name": name, "kind": kind})

    coverage = district_coverage(segment.raw_zone)
    for district_id in coverage["districtIds"]:
        if district := registry.districts_by_id.get(district_id):
            add_option(district.normalized_name, district.display_name, "district")

    for place in match_notice_places(segment.raw_zone):
        add_option(place.normalized_name, place.display_name, "settlement")

    for value in (segment.locality, *segment.landmarks):
        term = normalize_zone_term(value)
        if term is None or term in seen_terms:
            continue
        if _is_covered_by_reference_settlement(term, registry.unambiguous_settlement_terms):
            continue
        if not is_valid_landmark(value or "", term):
            continue
        add_option(term, value.strip(), subscription_kind(term))

    street_candidates: list[tuple[str, str]] = []
    seen_streets: set[str] = set()
    for street in parse_notice_streets(segment.raw_zone, include_aliases=True):
        kind = street["kind"]
        district_id = street["districtId"]
        for raw_name in (street["name"], *street.get("aliases", ())):
            bare_name = street_name_key(raw_name)
            if not bare_name:
                continue
            if district_id:
                record = registry.streets_by_term.get(street_term(district_id, kind, bare_name))
                matched_records = (record,) if record else ()
            else:
                records = registry.streets_by_kind_and_name.get((kind, bare_name), ())
                matched_records = records if len(records) == 1 else ()
            for record in matched_records:
                if record.normalized_name not in seen_streets:
                    seen_streets.add(record.normalized_name)
                    street_candidates.append((record.normalized_name, record.display_name))

    if len(street_candidates) <= _CARD_MAX_STREETS:
        for term, name in street_candidates:
            add_option(term, name, "street")

    return options


def _segment_example(segment: ParsedOutageSegment) -> ZonePublicationExample:
    return ZonePublicationExample(
        event_date=segment.event_date,
        starts_at=segment.starts_at,
        ends_at=segment.ends_at,
        duration_text=segment.duration_text,
        raw_zone=segment.raw_zone,
    )


def _is_covered_by_reference_settlement(term: str, unambiguous_terms: frozenset[str]) -> bool:
    if term in unambiguous_terms:
        return True
    if match := _RAW_SETTLEMENT_PREFIX_RE.match(term):
        return match.group(1) in unambiguous_terms
    return False


def _search_key(value: str) -> str:
    return _SEARCH_SEP_RE.sub(" ", value.casefold().replace("ё", "е")).strip()


def _entry_search_keys(entry: ZoneCatalogEntry) -> tuple[str, ...]:
    keys: list[str] = []
    for raw in (entry.display_name, *entry.aliases):
        folded = _search_key(raw)
        if folded and folded not in keys:
            keys.append(folded)
        if normalized := normalize_zone_term(raw):
            norm_key = _search_key(normalized)
            if norm_key and norm_key not in keys:
                keys.append(norm_key)
    if ":" not in entry.normalized_name:
        norm_key = _search_key(entry.normalized_name)
        if norm_key and norm_key not in keys:
            keys.append(norm_key)
    return tuple(keys)


def _catalog_sort_key(entry: ZoneCatalogEntry) -> tuple[int, bool, str, str]:
    return (
        _KIND_ORDER.get(entry.kind, 1),
        entry.last_mentioned_on is None,
        entry.display_name.casefold(),
        entry.normalized_name,
    )


def _is_newer_example(
    candidate: ZonePublicationExample | None,
    current: ZonePublicationExample | None,
) -> bool:
    if candidate is None:
        return False
    if current is None:
        return True
    return _example_order(candidate) > _example_order(current)


def _example_order(example: ZonePublicationExample) -> tuple[date, time, str, str]:
    end = example.ends_at.isoformat() if example.ends_at else example.duration_text or ""
    return (example.event_date, example.starts_at, end, example.raw_zone)
