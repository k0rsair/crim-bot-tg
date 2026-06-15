from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

from .city_resolver import GeoJsonCityResolver


def _normalize_city_key(value: str) -> str:
    return " ".join(value.strip().casefold().replace("ё", "е").split())


@dataclass(frozen=True)
class CityLookupResult:
    city: Optional[str]
    suggestions: Tuple[str, ...] = ()


class CityDirectory:
    def __init__(self, cities: Sequence[str]) -> None:
        unique_cities = []
        seen = set()
        for city in cities:
            normalized = _normalize_city_key(city)
            if not normalized or normalized in seen:
                continue
            unique_cities.append(city.strip())
            seen.add(normalized)
        self._cities = tuple(sorted(unique_cities))
        self._by_key: Dict[str, str] = {_normalize_city_key(city): city for city in self._cities}

    @classmethod
    def from_resolver(cls, resolver: GeoJsonCityResolver) -> "CityDirectory":
        return cls(boundary.name for boundary in resolver.boundaries)

    def list_cities(self) -> Tuple[str, ...]:
        return self._cities

    def resolve_user_input(self, raw_value: str) -> CityLookupResult:
        normalized = _normalize_city_key(raw_value)
        if not normalized:
            return CityLookupResult(city=None, suggestions=())

        exact_match = self._by_key.get(normalized)
        if exact_match is not None:
            return CityLookupResult(city=exact_match)

        close_matches = difflib.get_close_matches(normalized, self._by_key.keys(), n=5, cutoff=0.6)
        suggestions = tuple(self._by_key[key] for key in close_matches)
        return CityLookupResult(city=None, suggestions=suggestions)
