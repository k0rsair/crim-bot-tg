from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from toplivo_monitor.config import ConfigError, load_runtime_settings


class ConfigTests(unittest.TestCase):
    def test_load_runtime_settings_reads_env_file_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            env_path = root / ".env"
            geojson_path = root / "cities.geojson"
            geojson_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
            env_path.write_text(
                "\n".join(
                    [
                        "TELEGRAM_BOT_TOKEN=test-bot-token",
                        "TELEGRAM_CHAT_ID=777",
                        "TOPLIVO_DRY_RUN=true",
                        "TOPLIVO_STATION_HINTS=АТАН АЗС-205,ТЭС 1",
                        "TOPLIVO_GEOJSON_PATH=cities.geojson",
                    ]
                ),
                encoding="utf-8",
            )

            settings = load_runtime_settings(environ={}, project_root=root)

            self.assertEqual(settings.telegram_bot_token, "test-bot-token")
            self.assertEqual(settings.telegram_chat_id, "777")
            self.assertEqual(settings.target_city, "Евпатория")
            self.assertEqual(settings.station_hints, ("АТАН АЗС-205", "ТЭС 1"))
            self.assertEqual(settings.monitored_categories, ("ai92", "ai92p", "ai95", "ai95p", "ai100"))
            self.assertEqual(settings.geojson_path, geojson_path.resolve())
            self.assertEqual(settings.navigation_timeout_seconds, 90)
            self.assertTrue(settings.database_url.startswith("sqlite:///"))
            self.assertEqual(settings.poll_interval_seconds, 300)
            self.assertEqual(settings.default_subscription_interval_seconds, 300)
            self.assertEqual(settings.allowed_subscription_intervals_seconds, (300, 900, 1800, 3600))
            self.assertTrue(settings.dry_run)

    def test_load_runtime_settings_rejects_missing_telegram_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            with self.assertRaises(ConfigError):
                load_runtime_settings(environ={}, project_root=Path(tmp_dir))


if __name__ == "__main__":
    unittest.main()
