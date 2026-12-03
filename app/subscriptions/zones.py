from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.domain import ParsedOutageSegment
from app.sources.district_coverage import district_coverage
from app.sources.notice_streets import parse_notice_streets
from app.subscriptions.places import match_notice_places
from app.subscriptions.reference import (
    DISTRICT_FULL_PREFIX,
    DISTRICT_PREFIX,
    PLACE_PREFIX,
    STREET_PREFIX,
    district_full_term,
    district_term,
    parse_street_term,
    reference_registry,
    street_name_key,
    street_term,
)
from app.utils.text import comparable_name

_STRUCTURED_PREFIXES = (DISTRICT_FULL_PREFIX, DISTRICT_PREFIX, PLACE_PREFIX, STREET_PREFIX)


def normalize_zone_term(value: str | None) -> str | None:
    """Возвращает канонический ключ подписки или ``None`` для пустого значения."""
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    lowered = stripped.casefold().replace("ё", "е")
    if lowered.startswith(_STRUCTURED_PREFIXES):
        return lowered
    return comparable_name(stripped)


@dataclass(frozen=True)
class SegmentSubscriptionMatch:
    exact_terms: frozenset[str]
    full_city_districts: frozenset[str]
    reasons: Mapping[str, str]

    def matches(self, normalized_name: str) -> bool:
        if normalized_name in self.exact_terms:
            return True
        street = parse_street_term(normalized_name)
        return street is not None and street[0] in self.full_city_districts

    def reason_for(self, normalized_name: str) -> str | None:
        if normalized_name in self.reasons:
            return self.reasons[normalized_name]
        street = parse_street_term(normalized_name)
        if street is not None and street[0] in self.full_city_districts:
            return "отключение по всему району"
        return None


def segment_subscription_match(segment: ParsedOutageSegment) -> SegmentSubscriptionMatch:
    """Извлекает все подтверждённые ключи подписок, затронутые сегментом.

    Поддерживает:
    - явные населённые пункты и ориентиры из парсера (обратная совместимость);
    - канонические населённые пункты из справочника (единые правила с картой);
    - 5 районов Грозного и 15 муниципальных районов через ``district_coverage``;
    - улицы Грозного через ``parse_notice_streets`` и полные отключения их района.
    """
    registry = reference_registry()
    exact_terms: set[str] = set()
    reasons: dict[str, str] = {}

    for value in (segment.locality, *segment.landmarks):
        if term := normalize_zone_term(value):
            exact_terms.add(term)

    for place in match_notice_places(segment.raw_zone):
        exact_terms.add(place.normalized_name)

    coverage = district_coverage(segment.raw_zone)
    whole_districts = set(coverage["fullDistrictIds"])
    partial_districts = set(coverage["partialDistrictIds"])
    for district_id in coverage["districtIds"]:
        if district_id not in registry.districts_by_id:
            continue
        term = district_term(district_id)
        exact_terms.add(term)
        if district_id in whole_districts:
            reasons[term] = "весь район"
            full_term = district_full_term(district_id)
            exact_terms.add(full_term)
            reasons[full_term] = "весь район"
        elif district_id in partial_districts:
            reasons[term] = "частично в районе"
        else:
            reasons[term] = "упомянут район"

    for street in parse_notice_streets(segment.raw_zone, include_aliases=True):
        kind = street["kind"]
        district_id = street["districtId"]
        detail = street.get("detail")
        base_reason = f"упомянута улица ({detail})" if detail else "упомянута улица"

        for idx, raw_name in enumerate((street["name"], *street.get("aliases", ()))):
            bare_name = street_name_key(raw_name)
            if not bare_name:
                continue
            if idx == 0:
                reason = base_reason
            elif detail:
                reason = f"упомянута улица (указана как {street['name']}; {detail})"
            else:
                reason = f"упомянута улица (указана как {street['name']})"

            if district_id and district_id in registry.city_district_ids:
                term = street_term(district_id, kind, bare_name)
                exact_terms.add(term)
                if idx == 0:
                    reasons[term] = reason
                else:
                    reasons.setdefault(term, reason)
                continue

            candidates = registry.streets_by_kind_and_name.get((kind, bare_name), ())
            if len(candidates) == 1:
                term = candidates[0].normalized_name
                exact_terms.add(term)
                if idx == 0:
                    reasons[term] = reason
                else:
                    reasons.setdefault(term, reason)
            elif len(candidates) > 1:
                for candidate in candidates:
                    term = candidate.normalized_name
                    exact_terms.add(term)
                    reasons.setdefault(term, f"{reason}, район не уточнён")

    full_city_districts = frozenset(d for d in whole_districts if d in registry.city_district_ids)
    return SegmentSubscriptionMatch(
        exact_terms=frozenset(exact_terms),
        full_city_districts=full_city_districts,
        reasons=reasons,
    )


def segment_subscription_terms(segment: ParsedOutageSegment) -> frozenset[str]:
    """Возвращает множество точных ключей подписок, упомянутых в сегменте."""
    return segment_subscription_match(segment).exact_terms


def matching_subscription_terms(
    subscription_terms: Iterable[str],
    segment: ParsedOutageSegment,
) -> list[str]:
    """Находит подписки, затронутые структурированным сегментом."""
    match = segment_subscription_match(segment)
    return sorted(
        {
            normalized
            for value in subscription_terms
            if (normalized := normalize_zone_term(value)) is not None and match.matches(normalized)
        }
    )
