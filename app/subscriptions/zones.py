from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from app.domain import ParsedOutageSegment
from app.sources.district_coverage import district_coverage, fold_district_text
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
    coverage: dict[str, list[str]]
    settlements: tuple[str, ...]
    streets: tuple[str, ...]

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
    data = getattr(segment, "location_data", None)
    if data:
        return SegmentSubscriptionMatch(
            frozenset(data["terms"]), frozenset(data["city"]), data["reasons"], data["coverage"],
            tuple(data["settlements"]), tuple(data["streets"]),
        )
    return _match(segment, district_coverage(segment.raw_zone), "; ".join(_EXCEPTION.findall(segment.raw_zone)))


_EXCEPTION = re.compile(r"\b(?:кроме|исключая|за исключением)\b[^;\n]*", re.I)


def resolve_locations(segment: ParsedOutageSegment, title: str, preamble: str) -> ParsedOutageSegment:
    introduction = title + "\n" + preamble
    coverage = district_coverage(segment.raw_zone, preamble=fold_district_text(introduction))
    restrictions = "; ".join(_EXCEPTION.findall(introduction + "\n" + segment.raw_zone))
    match = _match(segment, coverage, restrictions)
    return replace(segment, location_data={
        "coverage": coverage, "terms": sorted(match.exact_terms), "city": sorted(match.full_city_districts),
        "reasons": dict(match.reasons), "restrictions": restrictions,
        "settlements": list(match.settlements), "streets": list(match.streets),
    })


def _match(segment: ParsedOutageSegment, coverage: dict, restrictions: str) -> SegmentSubscriptionMatch:
    registry = reference_registry()
    exact_terms: set[str] = set()
    reasons: dict[str, str] = {}

    for value in (segment.locality, *(segment.landmarks or [])):
        if term := normalize_zone_term(value):
            candidates = registry.settlements_by_alias.get(term, ())
            if not any(place.is_homonym for place in candidates):
                exact_terms.add(term)

    settlements = [p.normalized_name for p in match_notice_places(segment.raw_zone)]
    exact_terms.update(settlements)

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

    street_terms: dict[str, None] = {}
    for street in parse_notice_streets(segment.raw_zone, include_aliases=True):
        for record in registry.notice_streets(street):
            street_terms[record.normalized_name] = None
        kind = street["kind"]
        district_id = street["districtId"]
        detail = street.get("detail")
        base_reason = f"упомянута улица ({detail})" if detail else "упомянута улица"

        for raw_name in (street["name"], *street.get("aliases", ())):
            bare_name = street_name_key(raw_name)
            if not bare_name:
                continue
            candidates = registry.find_streets(kind, raw_name, district_id)
            targets = {record.normalized_name: record.bare_name for record in candidates}
            if district_id and district_id in registry.city_district_ids:
                # Previously saved names stay valid even if the registry uses a newer name.
                targets[street_term(district_id, kind, bare_name)] = bare_name
            for term, target in targets.items():
                direct = target == street_name_key(street["name"])
                reason = base_reason
                if not direct:
                    suffix = f"; {detail}" if detail else ""
                    reason = f"упомянута улица (указана как {street['name']}{suffix})"
                if not district_id and len(candidates) > 1:
                    reason += ", район не уточнён"
                exact_terms.add(term)
                if direct:
                    reasons[term] = reason
                else:
                    reasons.setdefault(term, reason)

    if restrictions:
        excluded = comparable_name(restrictions) or ""
        for term in exact_terms.copy():
            name = term.rsplit(":", 1)[-1]
            record = registry.streets_by_term.get(term) or registry.settlements_by_term.get(term)
            names = (name, *record.aliases) if record else (name,)
            if any(re.search(rf"(?<!\w){re.escape(n.casefold())}(?!\w)", excluded) for n in names):
                exact_terms.remove(term)
                reasons.pop(term, None)
            else:
                reasons[term] = ", ".join(filter(None, (reasons.get(term), restrictions)))
    full_city_districts = frozenset(d for d in whole_districts if d in registry.city_district_ids)
    return SegmentSubscriptionMatch(
        exact_terms=frozenset(exact_terms),
        full_city_districts=full_city_districts,
        reasons=reasons,
        coverage=coverage,
        settlements=tuple(term for term in settlements if term in exact_terms),
        streets=tuple(term for term in street_terms if term in exact_terms),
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
