from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from typing import Dict, List, Optional, Sequence, Tuple

from .city_resolver import GeoJsonCityResolver
from .models import FuelObservation, FuelSnapshot, FuelStatus, StationRecord


LOGGER = logging.getLogger(__name__)


FUEL_ALIASES = {
    "ai92": ("аи-92", "аи92", "ai92"),
    "ai92p": ("аи-92+", "аи92+", "ai92p", "аи-92 premium"),
    "ai95": ("аи-95", "аи95", "ai95"),
    "ai95p": ("аи-95+", "аи95+", "ai95p", "аи-95 premium"),
    "ai100": ("100", "аи-100", "аи100", "ai100"),
}


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def normalize_key(value: str) -> str:
    return normalize_text(value).casefold().replace("ё", "е")


def canonicalize_label(value: str) -> str:
    return re.sub(r"[^a-zа-я0-9+]+", "", normalize_key(value))


def classify_fuel_status(raw_text: str) -> FuelStatus:
    normalized = normalize_key(raw_text)
    if not normalized:
        return FuelStatus.UNKNOWN
    if any(token in normalized for token in ("нет", "отсутств", "недоступ", "законч", "0", "не продается")):
        return FuelStatus.UNAVAILABLE
    if any(token in normalized for token in ("есть", "доступ", "в наличии", "да", "+")):
        return FuelStatus.AVAILABLE
    return FuelStatus.UNKNOWN


@dataclass
class TableData:
    rows: List[List[str]]


class TableExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: List[TableData] = []
        self._inside_table = False
        self._inside_row = False
        self._inside_cell = False
        self._current_table: List[List[str]] = []
        self._current_row: List[str] = []
        self._current_cell: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple]) -> None:
        if tag == "table":
            self._inside_table = True
            self._current_table = []
        elif self._inside_table and tag == "tr":
            self._inside_row = True
            self._current_row = []
        elif self._inside_row and tag in {"th", "td"}:
            self._inside_cell = True
            self._current_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"th", "td"} and self._inside_cell:
            self._inside_cell = False
            self._current_row.append(normalize_text("".join(self._current_cell)))
        elif tag == "tr" and self._inside_row:
            self._inside_row = False
            if any(cell for cell in self._current_row):
                self._current_table.append(self._current_row)
        elif tag == "table" and self._inside_table:
            self._inside_table = False
            if self._current_table:
                self.tables.append(TableData(rows=self._current_table))

    def handle_data(self, data: str) -> None:
        if self._inside_cell:
            self._current_cell.append(data)


class FuelAvailabilityParser:
    def __init__(
        self,
        monitored_fuels: Sequence[str],
        target_city: str,
        station_hints: Sequence[str] = (),
        city_resolver: Optional[GeoJsonCityResolver] = None,
    ) -> None:
        self.monitored_fuels = tuple(monitored_fuels)
        self.target_city = target_city
        self.station_hints = tuple(station_hints)
        self.city_resolver = city_resolver

    def parse(self, html: str, source_url: str, filters: Dict[str, List[str]]) -> FuelSnapshot:
        LOGGER.debug(
            "[parser.FuelAvailabilityParser.parse] Parsing snapshot HTML",
            extra={
                "html_length": len(html),
                "target_city": self.target_city,
                "station_hints": list(self.station_hints),
                "monitored_fuels": list(self.monitored_fuels),
            },
        )
        catalog_stations = self.parse_station_records(html)
        stations = [station for station in catalog_stations if self._matches_target_city(station)]
        for station in catalog_stations:
            if station in stations:
                continue
            LOGGER.debug(
                "[parser.FuelAvailabilityParser.parse] Dropping station outside target city",
                extra={
                    "station_name": station.name,
                    "address": station.address,
                    "resolved_city": station.city,
                    "target_city": self.target_city,
                },
            )

        snapshot = FuelSnapshot.create(
            source_url=source_url,
            target_city=self.target_city,
            fetched_at=datetime.now(timezone.utc).isoformat(),
            filters=filters,
            stations=sorted(stations, key=lambda station: (station.name, station.address)),
            raw_html=html,
        )
        LOGGER.info(
            "[parser.FuelAvailabilityParser.parse] Snapshot parsed",
            extra={
                "catalog_station_count": len(catalog_stations),
                "station_count": len(snapshot.stations),
                "target_city": self.target_city,
                "raw_hash": snapshot.raw_hash,
            },
        )
        return snapshot

    def parse_station_records(self, html: str) -> List[StationRecord]:
        json_feature_stations = self._parse_json_feature_collection(html)
        if json_feature_stations is not None:
            LOGGER.info(
                "[parser.FuelAvailabilityParser.parse_station_records] Parsed JSON feature collection",
                extra={"station_count": len(json_feature_stations)},
            )
            return sorted(json_feature_stations, key=lambda station: (station.name, station.address))

        feature_stations = self._parse_feature_stations(html)
        if feature_stations:
            LOGGER.info(
                "[parser.FuelAvailabilityParser.parse_station_records] Parsed map features from script payload",
                extra={"station_count": len(feature_stations)},
            )
            return sorted(feature_stations, key=lambda station: (station.name, station.address))

        extractor = TableExtractor()
        extractor.feed(html)
        table = self._find_candidate_table(extractor.tables)
        if table is None:
            LOGGER.error(
                "[parser.FuelAvailabilityParser.parse_station_records] Candidate table not found",
                extra={"table_count": len(extractor.tables)},
            )
            raise ValueError("Could not find a table with fuel availability data")

        headers = table.rows[0]
        header_map = [normalize_key(header) for header in headers]
        fuel_columns = self._resolve_fuel_columns(header_map)
        station_name_index = self._pick_station_name_column(header_map)
        address_index = self._pick_address_column(header_map, station_name_index)

        stations: List[StationRecord] = []
        for row in table.rows[1:]:
            station = self._build_station(
                row=row,
                headers=headers,
                fuel_columns=fuel_columns,
                station_name_index=station_name_index,
                address_index=address_index,
            )
            if station is None:
                continue
            stations.append(station)
        return sorted(stations, key=lambda station: (station.name, station.address))

    def _find_candidate_table(self, tables: Sequence[TableData]) -> Optional[TableData]:
        for table in tables:
            if not table.rows:
                continue
            header_row = [normalize_key(cell) for cell in table.rows[0]]
            if any(self._header_matches_fuel(header) for header in header_row):
                return table
        return None

    def _resolve_fuel_columns(self, header_row: Sequence[str]) -> Dict[str, int]:
        fuel_columns: Dict[str, int] = {}
        for index, header in enumerate(header_row):
            for fuel_code in self.monitored_fuels:
                if self._header_matches_named_fuel(header, fuel_code):
                    fuel_columns[fuel_code] = index
        if not fuel_columns:
            LOGGER.warning(
                "[parser.FuelAvailabilityParser._resolve_fuel_columns] No explicit fuel columns matched",
                extra={"headers": list(header_row)},
            )
        return fuel_columns

    def _pick_station_name_column(self, header_row: Sequence[str]) -> int:
        for index, header in enumerate(header_row):
            if any(token in header for token in ("азс", "станц", "назван", "оператор")):
                return index
        return 0

    def _pick_address_column(self, header_row: Sequence[str], station_name_index: int) -> int:
        for index, header in enumerate(header_row):
            if any(token in header for token in ("адрес", "город", "населен")):
                return index
        return min(station_name_index + 1, max(len(header_row) - 1, 0))

    def _build_station(
        self,
        row: Sequence[str],
        headers: Sequence[str],
        fuel_columns: Dict[str, int],
        station_name_index: int,
        address_index: int,
    ) -> Optional[StationRecord]:
        if not row:
            return None
        if station_name_index >= len(row):
            return None
        station_name = normalize_text(row[station_name_index])
        address = normalize_text(row[address_index]) if address_index < len(row) else ""
        if not station_name and not address:
            return None

        fuels: Dict[str, FuelObservation] = {}
        for fuel_code in self.monitored_fuels:
            column_index = fuel_columns.get(fuel_code)
            raw_text = row[column_index] if column_index is not None and column_index < len(row) else ""
            fuels[fuel_code] = FuelObservation(
                fuel_code=fuel_code,
                status=classify_fuel_status(raw_text),
                raw_text=normalize_text(raw_text),
            )

        return StationRecord(
            name=station_name or "Неизвестная АЗС",
            address=address,
            city=self._infer_city(station_name, address),
            fuels=fuels,
        )

    def _matches_target_city(self, station: StationRecord) -> bool:
        if self.station_hints:
            normalized_station = (
                normalize_key(station.name),
                normalize_key(station.address),
            )
            for hint in self.station_hints:
                normalized_hint = normalize_key(hint)
                if any(normalized_hint in haystack for haystack in normalized_station if haystack):
                    return True
            return False

        target = normalize_key(self.target_city)
        haystacks = [normalize_key(station.city), normalize_key(station.address), normalize_key(station.name)]
        return any(target in haystack for haystack in haystacks if haystack)

    def _infer_city(self, station_name: str, address: str) -> str:
        target = normalize_key(self.target_city)
        for candidate in (address, station_name):
            normalized = normalize_key(candidate)
            if target and target in normalized:
                return self.target_city
        return normalize_text(address.split(",")[0]) if address else self.target_city

    def _header_matches_fuel(self, header: str) -> bool:
        return any(self._header_matches_named_fuel(header, fuel_code) for fuel_code in self.monitored_fuels)

    def _header_matches_named_fuel(self, header: str, fuel_code: str) -> bool:
        aliases = FUEL_ALIASES.get(fuel_code, (fuel_code,))
        header_token = canonicalize_label(header)
        alias_tokens = [canonicalize_label(alias) for alias in aliases]
        return header_token in alias_tokens

    def _parse_feature_stations(self, html: str) -> List[StationRecord]:
        features = []
        feature_pattern = re.compile(
            r'"type"\s*:\s*"Feature".*?"coordinates"\s*:\s*\[\s*"?(?P<lat>[\d.]+)"?\s*,\s*"?(?P<lon>[\d.]+)"?\s*\].*?"hintContent"\s*:\s*"(?P<hint>.*?)".*?"iconContent"\s*:\s*"(?P<icon>.*?)"',
            re.IGNORECASE | re.DOTALL,
        )
        for match in feature_pattern.finditer(html):
            station = self._build_station_from_feature(
                hint_content=match.group("hint"),
                icon_content=match.group("icon"),
                coordinates=(match.group("lat"), match.group("lon")),
            )
            if station is None:
                continue
            features.append(station)
        return features

    def _parse_json_feature_collection(self, html: str) -> Optional[List[StationRecord]]:
        stripped = html.strip()
        if not stripped.startswith("{"):
            return None

        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            return None

        if payload.get("type") != "FeatureCollection":
            return None

        features: List[StationRecord] = []
        for feature in payload.get("features", []):
            properties = feature.get("properties", {})
            geometry = feature.get("geometry", {})
            coordinates = geometry.get("coordinates", ["", ""])
            station = self._build_station_from_feature(
                hint_content=str(properties.get("hintContent", "")),
                icon_content=str(properties.get("iconContent", "")),
                coordinates=(
                    str(coordinates[0]) if len(coordinates) > 0 else "",
                    str(coordinates[1]) if len(coordinates) > 1 else "",
                ),
            )
            if station is None:
                continue
            features.append(station)
        return features

    def _build_station_from_feature(
        self,
        hint_content: str,
        icon_content: str,
        coordinates: Tuple[str, str],
    ) -> Optional[StationRecord]:
        station_name = normalize_text(unescape(re.sub(r"<[^>]+>", " ", hint_content)))
        if not station_name:
            return None

        icon_markup = unescape(icon_content)
        available_by_class = {
            "f92": "ai92",
            "f92p": "ai92p",
            "f95": "ai95",
            "f95p": "ai95p",
            "f100": "ai100",
        }
        available_fuels = set()
        for css_class, fuel_code in available_by_class.items():
            if css_class in icon_markup:
                available_fuels.add(fuel_code)

        fuels: Dict[str, FuelObservation] = {}
        for fuel_code in self.monitored_fuels:
            is_available = fuel_code in available_fuels
            raw_text = "Есть" if is_available else "Нет"
            fuels[fuel_code] = FuelObservation(
                fuel_code=fuel_code,
                status=FuelStatus.AVAILABLE if is_available else FuelStatus.UNAVAILABLE,
                raw_text=raw_text,
            )

        latitude, longitude = self._parse_site_coordinates(coordinates)
        address = "coords={0},{1}".format(coordinates[0], coordinates[1])
        city = self._resolve_feature_city(station_name, address, latitude, longitude)
        return StationRecord(
            name=station_name,
            address=address,
            city=city,
            latitude=latitude,
            longitude=longitude,
            fuels=fuels,
        )

    def _resolve_feature_city(
        self,
        station_name: str,
        address: str,
        latitude: Optional[float],
        longitude: Optional[float],
    ) -> str:
        if self.city_resolver is not None:
            resolved_city = self.city_resolver.resolve_city(latitude=latitude, longitude=longitude)
            if resolved_city:
                return resolved_city
        if self.station_hints:
            return self.target_city
        return self._infer_city(station_name, address)

    def _parse_site_coordinates(self, coordinates: Tuple[str, str]) -> Tuple[Optional[float], Optional[float]]:
        try:
            latitude = float(coordinates[0])
            longitude = float(coordinates[1])
        except (TypeError, ValueError):
            return (None, None)
        return (latitude, longitude)
