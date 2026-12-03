from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, time
from hashlib import sha256
from typing import Any

from app.domain import ParsedOutageSegment
from app.subscriptions.zones import normalize_zone_term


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
    last_mentioned_on: date
    example: ZonePublicationExample

    @property
    def selection_key(self) -> str:
        return zone_selection_key(self.normalized_name)

    def to_payload(self) -> dict[str, Any]:
        return {
            "display_name": self.display_name,
            "normalized_name": self.normalized_name,
            "last_mentioned_on": self.last_mentioned_on.isoformat(),
            "example": self.example.to_payload(),
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> ZoneCatalogEntry:
        return cls(
            display_name=str(payload["display_name"]),
            normalized_name=str(payload["normalized_name"]),
            last_mentioned_on=date.fromisoformat(str(payload["last_mentioned_on"])),
            example=ZonePublicationExample.from_payload(payload["example"]),
        )


@dataclass(frozen=True)
class ZoneSearchResult:
    normalized_query: str | None
    entries: tuple[ZoneCatalogEntry, ...]


class ZoneCatalog:
    """Каталог явных терминов и их последних примеров из публикаций.

    Каталог принимает только структурированные ``locality`` и ``landmarks``.
    Он не извлекает термины из района, улиц или ``raw_zone`` и не строит
    территориальные связи.
    """

    def __init__(self, entries: Iterable[ZoneCatalogEntry]) -> None:
        self._entries = tuple(sorted(entries, key=lambda entry: entry.normalized_name))

    @property
    def entries(self) -> tuple[ZoneCatalogEntry, ...]:
        return self._entries

    @classmethod
    def from_segments(cls, segments: Iterable[ParsedOutageSegment]) -> ZoneCatalog:
        latest_by_term: dict[str, ZoneCatalogEntry] = {}
        for segment in segments:
            for value in (segment.locality, *segment.landmarks):
                normalized_name = normalize_zone_term(value)
                if normalized_name is None:
                    continue
                candidate = ZoneCatalogEntry(
                    display_name=value.strip(),
                    normalized_name=normalized_name,
                    last_mentioned_on=segment.event_date,
                    example=ZonePublicationExample(
                        event_date=segment.event_date,
                        starts_at=segment.starts_at,
                        ends_at=segment.ends_at,
                        duration_text=segment.duration_text,
                        raw_zone=segment.raw_zone,
                    ),
                )
                current = latest_by_term.get(normalized_name)
                if current is None or _example_order(candidate.example) > _example_order(current.example):
                    latest_by_term[normalized_name] = candidate
        return cls(latest_by_term.values())

    @classmethod
    def from_payloads(cls, payloads: Iterable[Mapping[str, Any]]) -> ZoneCatalog:
        return cls(ZoneCatalogEntry.from_payload(payload) for payload in payloads)

    def to_payloads(self) -> list[dict[str, Any]]:
        return [entry.to_payload() for entry in self._entries]

    def search(self, query: str) -> ZoneSearchResult:
        normalized_query = normalize_zone_term(query)
        if normalized_query is None:
            return ZoneSearchResult(normalized_query=None, entries=())
        search_query = _search_key(normalized_query)
        matches = [
            entry
            for entry in self._entries
            if search_query in _search_key(entry.normalized_name)
        ]
        matches.sort(
            key=lambda entry: (
                not _search_key(entry.normalized_name).startswith(search_query),
                entry.normalized_name,
            )
        )
        return ZoneSearchResult(
            normalized_query=normalized_query,
            entries=tuple(matches),
        )

    def get_by_selection_key(self, selection_key: str) -> ZoneCatalogEntry | None:
        return next(
            (entry for entry in self._entries if entry.selection_key == selection_key),
            None,
        )


def zone_selection_key(normalized_name: str) -> str:
    return sha256(normalized_name.encode("utf-8")).hexdigest()[:32]


def segment_zone_options(segment: ParsedOutageSegment) -> list[dict[str, str]]:
    return [
        {"key": entry.selection_key, "name": entry.display_name}
        for entry in ZoneCatalog.from_segments([segment]).entries
    ]


_SEARCH_SEP_RE = re.compile(r"[\s-]+")


def _search_key(value: str) -> str:
    return _SEARCH_SEP_RE.sub(" ", value).strip()


def _example_order(example: ZonePublicationExample) -> tuple[date, time, str, str]:
    end = example.ends_at.isoformat() if example.ends_at else example.duration_text or ""
    return (example.event_date, example.starts_at, end, example.raw_zone)
