from __future__ import annotations

from collections.abc import Iterable

from app.domain import ParsedOutageSegment
from app.utils.text import comparable_name


def normalize_zone_term(value: str) -> str | None:
    """Возвращает ключ явной подписки или ``None`` для пустого значения."""
    return comparable_name(value)


def segment_subscription_terms(segment: ParsedOutageSegment) -> frozenset[str]:
    """Извлекает только явно опубликованные населённые пункты и ориентиры.

    Улицы и свободный текст намеренно не используются: подписка на термин
    источника не должна превращаться в вывод о территориальной принадлежности.
    """
    terms = (segment.locality, *segment.landmarks)
    return frozenset(term for value in terms if (term := normalize_zone_term(value)))


def matching_subscription_terms(
    subscription_terms: Iterable[str],
    segment: ParsedOutageSegment,
) -> list[str]:
    """Находит подписки, буквально упомянутые в структурированном сегменте."""
    published_terms = segment_subscription_terms(segment)
    return sorted(
        {
            normalized
            for value in subscription_terms
            if (normalized := normalize_zone_term(value)) in published_terms
        }
    )
