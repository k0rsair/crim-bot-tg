from __future__ import annotations

import unittest
from pathlib import Path

from toplivo_monitor.client import ToplivoClient
from toplivo_monitor.browser import is_barrier_html, is_map_ready_html
from toplivo_monitor.config import RuntimeSettings
from toplivo_monitor.payloads import build_filter_pairs, encode_filter_pairs


class ClientPayloadTests(unittest.TestCase):
    def test_build_filter_pairs_preserves_expected_post_order(self) -> None:
        pairs = build_filter_pairs(
            categories=("ai92", "ai92p", "ai95", "ai95p", "ai100"),
            payment_methods=("money",),
        )

        self.assertEqual(
            pairs,
            [
                ("category[]", "ai92"),
                ("category[]", "ai92p"),
                ("category[]", "ai95"),
                ("category[]", "ai95p"),
                ("category[]", "ai100"),
                ("payment[]", "money"),
            ],
        )

    def test_encode_filter_pairs_uses_repeated_form_keys(self) -> None:
        encoded = encode_filter_pairs(
            [
                ("category[]", "ai92"),
                ("category[]", "ai95"),
                ("payment[]", "money"),
            ]
        )

        self.assertEqual(encoded, "category%5B%5D=ai92&category%5B%5D=ai95&payment%5B%5D=money")

    def test_is_barrier_html_detects_krtech_barrier_markup(self) -> None:
        html = "<html><body>Включена DDos защита<script src='/cdn/krtech/barrier/scripts/short.js'></script></body></html>"
        self.assertTrue(is_barrier_html(html))

    def test_is_map_ready_html_detects_loaded_map_page(self) -> None:
        html = """
        <html>
          <head><title>Карта заправок</title></head>
          <body>
            <div id="map"></div>
            <script>window.fuelTranslations = {};</script>
            <ymaps class="ymaps-2-1-79-placemark-overlay"></ymaps>
          </body>
        </html>
        """
        self.assertTrue(is_map_ready_html(html))

    def test_catalog_fetch_keeps_remote_payment_filter(self) -> None:
        settings = RuntimeSettings(
            base_url="https://toplivo.rk.gov.ru/",
            target_city="Евпатория",
            station_hints=(),
            monitored_categories=("ai92", "ai92p", "ai95", "ai95p", "ai100"),
            payment_methods=("money",),
            poll_interval_seconds=300,
            request_timeout_seconds=45,
            navigation_timeout_seconds=90,
            barrier_wait_seconds=6,
            max_barrier_attempts=3,
            max_network_retries=2,
            telegram_bot_token="token",
            telegram_chat_id="",
            telegram_update_timeout_seconds=10,
            subscription_db_file=Path(".state/subscribers.sqlite3"),
            database_url="sqlite:////tmp/subscribers.sqlite3",
            default_subscription_interval_seconds=300,
            allowed_subscription_intervals_seconds=(300, 900, 1800),
            state_dir=Path(".state"),
            state_file=Path(".state/last_snapshot.json"),
            browser_profile_dir=Path("playwright-profile"),
            session_state_file=Path(".state/session_state.json"),
            geojson_path=Path("data/crimea-cities.geojson"),
            geojson_city_property_names=("name",),
            log_level="DEBUG",
            dry_run=True,
        )
        client = ToplivoClient(settings=settings, browser_session=None)  # type: ignore[arg-type]

        payload_pairs = client._build_catalog_payload_pairs()

        self.assertEqual(
            payload_pairs,
            [
                ("category[]", "ai92"),
                ("category[]", "ai92p"),
                ("category[]", "ai95"),
                ("category[]", "ai95p"),
                ("category[]", "ai100"),
                ("payment[]", "money"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
