from __future__ import annotations

import unittest
from pathlib import Path

from toplivo_monitor.city_resolver import GeoJsonCityResolver


SAMPLE_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "Евпатория"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [33.30, 45.15],
                        [33.50, 45.15],
                        [33.50, 45.25],
                        [33.30, 45.25],
                        [33.30, 45.15],
                    ]
                ],
            },
        },
        {
            "type": "Feature",
            "properties": {"name": "Симферополь"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [34.05, 44.90],
                        [34.18, 44.90],
                        [34.18, 45.02],
                        [34.05, 45.02],
                        [34.05, 44.90],
                    ]
                ],
            },
        },
    ],
}


class GeoJsonCityResolverTests(unittest.TestCase):
    def test_resolve_city_matches_station_coordinates(self) -> None:
        resolver = GeoJsonCityResolver.from_geojson_payload(SAMPLE_GEOJSON, property_names=("name",))

        city = resolver.resolve_city(latitude=45.1907635, longitude=33.3679049)

        self.assertEqual(city, "Евпатория")

    def test_resolve_city_returns_none_for_points_outside_boundaries(self) -> None:
        resolver = GeoJsonCityResolver.from_geojson_payload(SAMPLE_GEOJSON, property_names=("name",))

        city = resolver.resolve_city(latitude=45.40, longitude=34.40)

        self.assertIsNone(city)

    def test_real_geojson_assigns_ataan_azs_5_to_simferopol(self) -> None:
        resolver = GeoJsonCityResolver.from_file(
            Path(__file__).resolve().parent.parent / "data" / "crimea-cities.geojson",
            property_names=("name",),
        )

        city = resolver.resolve_city(latitude=44.98564, longitude=34.12772)

        self.assertEqual(city, "Симферополь")

    def test_real_geojson_keeps_evpatoria_point_in_evpatoria(self) -> None:
        resolver = GeoJsonCityResolver.from_file(
            Path(__file__).resolve().parent.parent / "data" / "crimea-cities.geojson",
            property_names=("name",),
        )

        city = resolver.resolve_city(latitude=45.1907635, longitude=33.3679049)

        self.assertEqual(city, "Евпатория")


if __name__ == "__main__":
    unittest.main()
