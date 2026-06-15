from __future__ import annotations

import unittest

from toplivo_monitor.diff import compute_snapshot_diff
from toplivo_monitor.message_builder import (
    build_change_report_message,
    build_failure_notice_message,
    build_initial_snapshot_message,
    build_recovery_notice_message,
)
from toplivo_monitor.models import FuelObservation, FuelSnapshot, FuelStatus, StationRecord


def build_snapshot(ai92_status: FuelStatus, ai95_status: FuelStatus) -> FuelSnapshot:
    station = StationRecord(
        name="АТАН АЗС-205",
        address="coords=45.0159,34.16456",
        city="Евпатория",
        latitude=45.0159,
        longitude=34.16456,
        fuels={
            "ai92": FuelObservation("ai92", ai92_status, ai92_status.value),
            "ai95": FuelObservation("ai95", ai95_status, ai95_status.value),
        },
    )
    return FuelSnapshot.create(
        source_url="https://toplivo.rk.gov.ru/",
        target_city="Евпатория",
        fetched_at="2026-06-14T00:00:00+00:00",
        filters={"category": ["ai92", "ai95"], "payment": ["money"], "station_hints": ["АТАН АЗС-205"]},
        stations=[station],
        raw_html=ai92_status.value + ai95_status.value,
    )


class MessageBuilderTests(unittest.TestCase):
    def test_build_initial_snapshot_message_mentions_station_and_available_fuel(self) -> None:
        snapshot = build_snapshot(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)

        message = build_initial_snapshot_message(snapshot)

        self.assertIn("АТАН АЗС-205", message)
        self.assertIn("АИ-92", message)
        self.assertIn("АТАН АЗС-205", message)

    def test_build_change_report_message_mentions_new_fuel_and_map_link(self) -> None:
        previous = build_snapshot(FuelStatus.UNAVAILABLE, FuelStatus.UNAVAILABLE)
        current = build_snapshot(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)
        diff = compute_snapshot_diff(previous=previous, current=current)

        message = build_change_report_message(current, diff)

        self.assertIn("появилось топливо", message.lower())
        self.assertIn("АИ-92", message)
        self.assertIn("Появилось: АИ-92", message)
        self.assertIn("Сейчас доступно: АИ-92", message)
        self.assertIn("yandex.ru/maps", message)

    def test_build_failure_and_recovery_messages(self) -> None:
        snapshot = build_snapshot(FuelStatus.AVAILABLE, FuelStatus.AVAILABLE)

        failure_message = build_failure_notice_message("barrier timeout", 2)
        recovery_message = build_recovery_notice_message(snapshot, 2)

        self.assertIn("barrier timeout", failure_message)
        self.assertIn("восстановление", recovery_message.lower())

    def test_build_initial_snapshot_message_handles_empty_station_list(self) -> None:
        snapshot = FuelSnapshot.create(
            source_url="https://toplivo.rk.gov.ru/",
            target_city="Евпатория",
            fetched_at="2026-06-14T00:00:00+00:00",
            filters={"category": ["ai92"], "payment": ["money"]},
            stations=[],
            raw_html="empty",
        )

        message = build_initial_snapshot_message(snapshot)

        self.assertIn("доступных АЗС нет", message)

    def test_build_initial_snapshot_message_mentions_map_link(self) -> None:
        snapshot = build_snapshot(FuelStatus.AVAILABLE, FuelStatus.AVAILABLE)

        message = build_initial_snapshot_message(snapshot)

        self.assertIn("Яндекс Карты", message)
        self.assertIn("yandex.ru/maps", message)


if __name__ == "__main__":
    unittest.main()
