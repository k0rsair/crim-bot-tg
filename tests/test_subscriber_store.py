from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from toplivo_monitor.models import FuelObservation, FuelSnapshot, FuelStatus, StationRecord
from toplivo_monitor.subscriber_store import SQLiteSubscriberStore


def build_snapshot() -> FuelSnapshot:
    station = StationRecord(
        name="АТАН АЗС-205",
        address="coords=45.0159,34.16456",
        city="Евпатория",
        latitude=45.0159,
        longitude=34.16456,
        fuels={
            "ai92": FuelObservation("ai92", FuelStatus.AVAILABLE, FuelStatus.AVAILABLE.value),
        },
    )
    return FuelSnapshot.create(
        source_url="https://toplivo.rk.gov.ru/",
        target_city="Евпатория",
        fetched_at="2026-06-14T12:00:00+00:00",
        filters={"category": ["ai92"], "payment": ["money"]},
        stations=[station],
        raw_html="snapshot-seed",
    )


class SQLiteSubscriberStoreTests(unittest.TestCase):
    def test_delivery_state_persists_last_message_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = SQLiteSubscriberStore(Path(tmp_dir) / "subscribers.sqlite3")
            snapshot = build_snapshot()

            store.save_delivery_state(
                chat_id=777,
                snapshot=snapshot,
                last_sent_at="2026-06-14T12:00:00+00:00",
                last_message_text="Текущий статус по топливу",
                last_error=None,
            )

            delivery_state = store.get_delivery_state(777)

            self.assertEqual(delivery_state.last_message_text, "Текущий статус по топливу")
            self.assertIsNotNone(delivery_state.last_snapshot)
            self.assertEqual(delivery_state.last_snapshot.target_city, "Евпатория")


if __name__ == "__main__":
    unittest.main()
