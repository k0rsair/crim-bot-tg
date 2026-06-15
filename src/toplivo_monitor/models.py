from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class FuelStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


@dataclass
class FuelObservation:
    fuel_code: str
    status: FuelStatus
    raw_text: str

    def to_dict(self) -> Dict[str, str]:
        return {
            "fuel_code": self.fuel_code,
            "status": self.status.value,
            "raw_text": self.raw_text,
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, str]) -> "FuelObservation":
        return cls(
            fuel_code=payload["fuel_code"],
            status=FuelStatus(payload["status"]),
            raw_text=payload.get("raw_text", ""),
        )


@dataclass
class StationRecord:
    name: str
    address: str
    city: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    fuels: Dict[str, FuelObservation] = field(default_factory=dict)

    def key(self) -> str:
        normalized = _normalize_station_key("{0} {1}".format(self.name, self.address))
        return normalized or _normalize_station_key(self.name)

    def to_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "address": self.address,
            "city": self.city,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "fuels": {fuel_code: observation.to_dict() for fuel_code, observation in self.fuels.items()},
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, object]) -> "StationRecord":
        raw_fuels = payload.get("fuels", {})
        fuels = {
            fuel_code: FuelObservation.from_dict(observation)
            for fuel_code, observation in raw_fuels.items()
        }
        return cls(
            name=str(payload.get("name", "")),
            address=str(payload.get("address", "")),
            city=str(payload.get("city", "")),
            latitude=_parse_optional_float(payload.get("latitude")),
            longitude=_parse_optional_float(payload.get("longitude")),
            fuels=fuels,
        )


@dataclass
class FuelSnapshot:
    source_url: str
    target_city: str
    fetched_at: str
    filters: Dict[str, List[str]]
    stations: List[StationRecord]
    raw_hash: str

    @classmethod
    def create(
        cls,
        source_url: str,
        target_city: str,
        fetched_at: str,
        filters: Dict[str, List[str]],
        stations: List[StationRecord],
        raw_html: str,
    ) -> "FuelSnapshot":
        return cls(
            source_url=source_url,
            target_city=target_city,
            fetched_at=fetched_at,
            filters=filters,
            stations=stations,
            raw_hash=hashlib.sha256(raw_html.encode("utf-8")).hexdigest(),
        )

    def to_dict(self) -> Dict[str, object]:
        return {
            "source_url": self.source_url,
            "target_city": self.target_city,
            "fetched_at": self.fetched_at,
            "filters": self.filters,
            "stations": [station.to_dict() for station in self.stations],
            "raw_hash": self.raw_hash,
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, object]) -> "FuelSnapshot":
        stations = [StationRecord.from_dict(item) for item in payload.get("stations", [])]
        return cls(
            source_url=str(payload.get("source_url", "")),
            target_city=str(payload.get("target_city", "")),
            fetched_at=str(payload.get("fetched_at", "")),
            filters=dict(payload.get("filters", {})),
            stations=stations,
            raw_hash=str(payload.get("raw_hash", "")),
        )


def _normalize_station_key(value: str) -> str:
    normalized = value.casefold().replace("ё", "е")
    normalized = re.sub(r"[^a-zа-я0-9]+", "-", normalized)
    return normalized.strip("-")


def _parse_optional_float(value: object) -> Optional[float]:
    if value in {None, ""}:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
