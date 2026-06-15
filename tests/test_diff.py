from __future__ import annotations

import unittest

from toplivo_monitor.diff import compute_snapshot_diff
from toplivo_monitor.models import FuelObservation, FuelSnapshot, FuelStatus, StationRecord


def build_snapshot(ai92_status: FuelStatus, ai95_status: FuelStatus) -> FuelSnapshot:
    station = StationRecord(
        name="АЗС ТЭС №1",
        address="Евпатория, ул. Интернациональная, 10",
        city="Евпатория",
        latitude=45.1900,
        longitude=33.3660,
        fuels={
            "ai92": FuelObservation("ai92", ai92_status, ai92_status.value),
            "ai95": FuelObservation("ai95", ai95_status, ai95_status.value),
        },
    )
    return FuelSnapshot.create(
        source_url="https://toplivo.rk.gov.ru/",
        target_city="Евпатория",
        fetched_at="2026-06-14T00:00:00+00:00",
        filters={"category": ["ai92", "ai95"], "payment": ["money"]},
        stations=[station],
        raw_html=ai92_status.value + ai95_status.value,
    )


class DiffTests(unittest.TestCase):
    def test_initial_snapshot_marks_all_stations_as_initial(self) -> None:
        current = build_snapshot(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)

        diff = compute_snapshot_diff(previous=None, current=current)

        self.assertTrue(diff.is_initial)
        self.assertEqual(len(diff.station_changes), 1)
        self.assertEqual(diff.station_changes[0].change_type, "initial")

    def test_changed_fuel_is_detected(self) -> None:
        previous = build_snapshot(FuelStatus.UNAVAILABLE, FuelStatus.UNAVAILABLE)
        current = build_snapshot(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)

        diff = compute_snapshot_diff(previous=previous, current=current)

        self.assertFalse(diff.is_initial)
        self.assertEqual(len(diff.station_changes), 1)
        fuel_change = diff.station_changes[0].fuel_changes[0]
        self.assertEqual(fuel_change.fuel_code, "ai92")
        self.assertEqual(fuel_change.previous_status, FuelStatus.UNAVAILABLE)
        self.assertEqual(fuel_change.current_status, FuelStatus.AVAILABLE)

    def test_fuel_disappearance_is_ignored(self) -> None:
        previous = build_snapshot(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)
        current = build_snapshot(FuelStatus.UNAVAILABLE, FuelStatus.UNAVAILABLE)

        diff = compute_snapshot_diff(previous=previous, current=current)

        self.assertFalse(diff.is_initial)
        self.assertEqual(diff.station_changes, [])


if __name__ == "__main__":
    unittest.main()
