from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


LOGGER = logging.getLogger(__name__)

Coordinate = Tuple[float, float]


@dataclass(frozen=True)
class PolygonShape:
    rings: Tuple[Tuple[Coordinate, ...], ...]

    def contains(self, point: Coordinate) -> bool:
        if not self.rings:
            return False
        outer_ring = self.rings[0]
        if not _point_in_ring(point, outer_ring):
            return False
        for hole_ring in self.rings[1:]:
            if _point_in_ring(point, hole_ring):
                return False
        return True


@dataclass(frozen=True)
class CityBoundary:
    name: str
    polygons: Tuple[PolygonShape, ...]
    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float

    def contains(self, point: Coordinate) -> bool:
        lon, lat = point
        if lon < self.min_lon or lon > self.max_lon or lat < self.min_lat or lat > self.max_lat:
            return False
        return any(polygon.contains(point) for polygon in self.polygons)


class GeoJsonCityResolver:
    def __init__(self, boundaries: Sequence[CityBoundary]) -> None:
        self.boundaries = tuple(boundaries)

    @classmethod
    def from_file(cls, file_path: Path, property_names: Sequence[str]) -> "GeoJsonCityResolver":
        LOGGER.debug(
            "[city_resolver.GeoJsonCityResolver.from_file] Loading GeoJSON city boundaries",
            extra={"path": str(file_path), "property_names": list(property_names)},
        )
        payload = json.loads(file_path.read_text(encoding="utf-8"))
        return cls.from_geojson_payload(payload=payload, property_names=property_names)

    @classmethod
    def from_geojson_payload(
        cls,
        payload: Dict[str, Any],
        property_names: Sequence[str],
    ) -> "GeoJsonCityResolver":
        if payload.get("type") != "FeatureCollection":
            raise ValueError("GeoJSON file must contain a FeatureCollection")

        property_name_candidates = tuple(property_names)
        boundaries: List[CityBoundary] = []
        for feature in payload.get("features", []):
            geometry = feature.get("geometry") or {}
            polygons = _extract_polygons(geometry)
            if not polygons:
                continue

            properties = feature.get("properties") or {}
            city_name = _pick_city_name(properties, property_name_candidates)
            if not city_name:
                LOGGER.warning(
                    "[city_resolver.GeoJsonCityResolver.from_geojson_payload] Skipping feature without a city name",
                    extra={"properties": sorted(properties)},
                )
                continue

            bounds = _compute_bounds(polygons)
            boundaries.append(
                CityBoundary(
                    name=city_name,
                    polygons=tuple(polygons),
                    min_lon=bounds[0],
                    min_lat=bounds[1],
                    max_lon=bounds[2],
                    max_lat=bounds[3],
                )
            )

        if not boundaries:
            raise ValueError("GeoJSON file does not contain named Polygon or MultiPolygon features")

        LOGGER.info(
            "[city_resolver.GeoJsonCityResolver.from_geojson_payload] GeoJSON city boundaries loaded",
            extra={"boundary_count": len(boundaries)},
        )
        return cls(boundaries)

    def resolve_city(self, latitude: Optional[float], longitude: Optional[float]) -> Optional[str]:
        if latitude is None or longitude is None:
            return None
        point = (longitude, latitude)
        for boundary in self.boundaries:
            if boundary.contains(point):
                return boundary.name
        return None


def _pick_city_name(properties: Dict[str, Any], property_names: Sequence[str]) -> Optional[str]:
    for property_name in property_names:
        value = properties.get(property_name)
        if isinstance(value, str) and value.strip():
            return value.strip()

    normalized_name_map = {str(key).casefold(): value for key, value in properties.items()}
    for property_name in property_names:
        value = normalized_name_map.get(property_name.casefold())
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_polygons(geometry: Dict[str, Any]) -> List[PolygonShape]:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Polygon" and isinstance(coordinates, list):
        polygon = _parse_polygon(coordinates)
        return [polygon] if polygon else []
    if geometry_type == "MultiPolygon" and isinstance(coordinates, list):
        polygons: List[PolygonShape] = []
        for raw_polygon in coordinates:
            polygon = _parse_polygon(raw_polygon)
            if polygon:
                polygons.append(polygon)
        return polygons
    return []


def _parse_polygon(raw_polygon: Any) -> Optional[PolygonShape]:
    if not isinstance(raw_polygon, list):
        return None
    rings: List[Tuple[Coordinate, ...]] = []
    for raw_ring in raw_polygon:
        ring = _parse_ring(raw_ring)
        if ring:
            rings.append(ring)
    if not rings:
        return None
    return PolygonShape(rings=tuple(rings))


def _parse_ring(raw_ring: Any) -> Optional[Tuple[Coordinate, ...]]:
    if not isinstance(raw_ring, list):
        return None
    ring: List[Coordinate] = []
    for coordinate_pair in raw_ring:
        parsed = _parse_coordinate_pair(coordinate_pair)
        if parsed is None:
            continue
        ring.append(parsed)
    if len(ring) < 3:
        return None
    return tuple(ring)


def _parse_coordinate_pair(value: Any) -> Optional[Coordinate]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    try:
        lon = float(value[0])
        lat = float(value[1])
    except (TypeError, ValueError):
        return None
    return (lon, lat)


def _compute_bounds(polygons: Iterable[PolygonShape]) -> Tuple[float, float, float, float]:
    all_points = [point for polygon in polygons for ring in polygon.rings for point in ring]
    longitudes = [point[0] for point in all_points]
    latitudes = [point[1] for point in all_points]
    return (min(longitudes), min(latitudes), max(longitudes), max(latitudes))


def _point_in_ring(point: Coordinate, ring: Sequence[Coordinate]) -> bool:
    x, y = point
    inside = False
    for index in range(len(ring)):
        x1, y1 = ring[index]
        x2, y2 = ring[(index + 1) % len(ring)]
        intersects = ((y1 > y) != (y2 > y)) and (
            x < ((x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12)) + x1
        )
        if intersects:
            inside = not inside
    return inside
