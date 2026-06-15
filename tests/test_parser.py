from __future__ import annotations

import unittest
from pathlib import Path

from toplivo_monitor.city_resolver import GeoJsonCityResolver
from toplivo_monitor.models import FuelStatus
from toplivo_monitor.parser import FuelAvailabilityParser


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "results_page.html"


class ParserTests(unittest.TestCase):
    def test_parser_uses_geojson_boundaries_to_filter_city(self) -> None:
        resolver = GeoJsonCityResolver.from_geojson_payload(
            payload={
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"name": "Евпатория"},
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [
                                [
                                    [34.10, 44.99],
                                    [34.25, 44.99],
                                    [34.25, 45.08],
                                    [34.10, 45.08],
                                    [34.10, 44.99],
                                ]
                            ],
                        },
                    }
                ],
            },
            property_names=("name",),
        )
        parser = FuelAvailabilityParser(
            monitored_fuels=("ai92", "ai92p", "ai95", "ai95p", "ai100"),
            target_city="Евпатория",
            city_resolver=resolver,
        )
        html = """
        {"type":"FeatureCollection","features":[
            {"type":"Feature","id":107,"geometry":{"type":"Point","coordinates":["45.0159","34.16456"]},"properties":{"hintContent":"АТАН АЗС-205","iconContent":"<b class='f92'>92</b><b class='f95'>95</b>"}},
            {"type":"Feature","id":108,"geometry":{"type":"Point","coordinates":["45.2000","34.5000"]},"properties":{"hintContent":"АЗС ВНЕ ГОРОДА","iconContent":"<b class='f92'>92</b>"}}
        ]}
        """

        snapshot = parser.parse(
            html=html,
            source_url="https://toplivo.rk.gov.ru/",
            filters={"category": ["ai92", "ai92p", "ai95", "ai95p", "ai100"], "payment": ["money"]},
        )

        self.assertEqual(len(snapshot.stations), 1)
        station = snapshot.stations[0]
        self.assertEqual(station.city, "Евпатория")
        self.assertEqual(station.latitude, 45.0159)
        self.assertEqual(station.longitude, 34.16456)

    def test_parser_filters_to_target_city_and_extracts_fuels(self) -> None:
        parser = FuelAvailabilityParser(
            monitored_fuels=("ai92", "ai92p", "ai95", "ai95p", "ai100"),
            target_city="Евпатория",
        )

        html = FIXTURE_PATH.read_text(encoding="utf-8")
        snapshot = parser.parse(
            html=html,
            source_url="https://toplivo.rk.gov.ru/",
            filters={"category": ["ai92", "ai92p", "ai95", "ai95p", "ai100"], "payment": ["money"]},
        )

        self.assertEqual(len(snapshot.stations), 1)
        station = snapshot.stations[0]
        self.assertEqual(station.city, "Евпатория")
        self.assertEqual(station.name, "АЗС ТЭС №1")
        self.assertEqual(station.fuels["ai92"].status, FuelStatus.AVAILABLE)
        self.assertEqual(station.fuels["ai92p"].status, FuelStatus.UNAVAILABLE)

    def test_parser_can_extract_station_feature_objects_by_hint_content(self) -> None:
        parser = FuelAvailabilityParser(
            monitored_fuels=("ai92", "ai92p", "ai95", "ai95p", "ai100"),
            target_city="Евпатория",
            station_hints=("АТАН АЗС-205",),
        )
        html = """
        <script>
        const points = [{
            "type": "Feature",
            "id": 107,
            "geometry": {
                "type": "Point",
                "coordinates": ["45.0159", "34.16456"]
            },
            "properties": {
                "hintContent": "АТАН АЗС-205",
                "iconContent": "<b class='f100'>100</b><b class='f92'>92</b><b class='f95'>95</b>"
            }
        }];
        </script>
        """

        snapshot = parser.parse(
            html=html,
            source_url="https://toplivo.rk.gov.ru/",
            filters={"category": ["ai92", "ai92p", "ai95", "ai95p", "ai100"], "payment": ["money"]},
        )

        self.assertEqual(len(snapshot.stations), 1)
        station = snapshot.stations[0]
        self.assertEqual(station.name, "АТАН АЗС-205")
        self.assertEqual(station.fuels["ai92"].status, FuelStatus.AVAILABLE)
        self.assertEqual(station.fuels["ai92p"].status, FuelStatus.UNAVAILABLE)
        self.assertEqual(station.fuels["ai95"].status, FuelStatus.AVAILABLE)
        self.assertEqual(station.fuels["ai100"].status, FuelStatus.AVAILABLE)

    def test_parser_can_extract_plain_json_feature_collection(self) -> None:
        parser = FuelAvailabilityParser(
            monitored_fuels=("ai92", "ai92p", "ai95", "ai95p", "ai100"),
            target_city="Евпатория",
            station_hints=("АТАН АЗС-205",),
        )
        html = """
        {"type":"FeatureCollection","features":[{"type":"Feature","id":107,"geometry":{"type":"Point","coordinates":["45.0159","34.16456"]},"properties":{"hintContent":"АТАН АЗС-205","iconContent":"<b class='f100'>100</b><b class='f92'>92</b><b class='f95'>95</b>"}}]}
        """

        snapshot = parser.parse(
            html=html,
            source_url="https://toplivo.rk.gov.ru/",
            filters={"category": ["ai92", "ai92p", "ai95", "ai95p", "ai100"], "payment": ["money"]},
        )

        self.assertEqual(len(snapshot.stations), 1)
        station = snapshot.stations[0]
        self.assertEqual(station.name, "АТАН АЗС-205")
        self.assertEqual(station.fuels["ai92"].status, FuelStatus.AVAILABLE)
        self.assertEqual(station.fuels["ai95"].status, FuelStatus.AVAILABLE)
        self.assertEqual(station.fuels["ai100"].status, FuelStatus.AVAILABLE)


if __name__ == "__main__":
    unittest.main()
