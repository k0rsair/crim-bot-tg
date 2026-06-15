from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from toplivo_monitor.bot import BotPollResult
from toplivo_monitor.config import RuntimeSettings
from toplivo_monitor.models import FuelObservation, FuelStatus, StationRecord
from toplivo_monitor.scheduler import SubscriberMonitorRunner
from toplivo_monitor.state import MonitorStateStore
from toplivo_monitor.subscriber_store import DeliveryState, Subscriber


def build_settings(tmp_path: Path) -> RuntimeSettings:
    state_dir = tmp_path / "state"
    profile_dir = tmp_path / "profile"
    geojson_path = tmp_path / "cities.geojson"
    geojson_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    return RuntimeSettings(
        base_url="https://toplivo.rk.gov.ru/",
        target_city="Евпатория",
        station_hints=(),
        monitored_categories=("ai92", "ai95"),
        payment_methods=("money",),
        poll_interval_seconds=300,
        request_timeout_seconds=45,
        navigation_timeout_seconds=90,
        barrier_wait_seconds=6,
        max_barrier_attempts=3,
        max_network_retries=2,
        telegram_bot_token="test-token",
        telegram_chat_id="",
        telegram_update_timeout_seconds=10,
        subscription_db_file=state_dir / "subscribers.sqlite3",
        database_url="sqlite:///{0}".format((state_dir / "subscribers.sqlite3").as_posix()),
        default_subscription_interval_seconds=300,
        allowed_subscription_intervals_seconds=(300, 900, 1800),
        state_dir=state_dir,
        state_file=state_dir / "last_snapshot.json",
        browser_profile_dir=profile_dir,
        session_state_file=state_dir / "session_state.json",
        geojson_path=geojson_path,
        geojson_city_property_names=("name",),
        log_level="DEBUG",
        dry_run=True,
    )


def build_station(ai92_status: FuelStatus, ai95_status: FuelStatus) -> StationRecord:
    return StationRecord(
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


class FakeClient:
    def __init__(self) -> None:
        self.html = '{"type":"FeatureCollection","features":[]}'

    def fetch_catalog_html(self) -> str:
        return self.html


class FakeParser:
    def __init__(self, stations) -> None:
        self.stations = list(stations)

    def parse_station_records(self, html: str):
        return list(self.stations)


class FakeBot:
    def poll_updates(self, timeout_seconds: int) -> BotPollResult:
        return BotPollResult()


class FakeTelegramApi:
    def __init__(self) -> None:
        self.messages = []

    def send_message(self, chat_id: int, text: str, reply_markup=None):
        self.messages.append((chat_id, text, reply_markup))
        return {"message_id": len(self.messages)}


class FakeSubscriberStore:
    def __init__(self, subscribers):
        self.subscribers = {subscriber.chat_id: subscriber for subscriber in subscribers}
        self.delivery_states = {subscriber.chat_id: DeliveryState(chat_id=subscriber.chat_id) for subscriber in subscribers}

    def list_active_subscribers(self):
        return [subscriber for subscriber in self.subscribers.values() if subscriber.is_active]

    def get_subscriber(self, chat_id: int):
        return self.subscribers.get(chat_id)

    def upsert_subscriber(self, subscriber):
        self.subscribers[subscriber.chat_id] = subscriber

    def deactivate_subscriber(self, chat_id: int) -> None:
        subscriber = self.subscribers[chat_id]
        self.subscribers[chat_id] = Subscriber(
            chat_id=subscriber.chat_id,
            city=subscriber.city,
            fuel_codes=subscriber.fuel_codes,
            interval_seconds=subscriber.interval_seconds,
            is_active=False,
            username=subscriber.username,
            full_name=subscriber.full_name,
        )

    def get_conversation(self, chat_id: int):
        return None

    def save_conversation(self, state) -> None:
        return None

    def clear_conversation(self, chat_id: int) -> None:
        return None

    def get_delivery_state(self, chat_id: int) -> DeliveryState:
        return self.delivery_states.get(chat_id, DeliveryState(chat_id=chat_id))

    def save_delivery_state(self, chat_id: int, snapshot, last_sent_at, last_message_text=None, last_error=None) -> None:
        self.delivery_states[chat_id] = DeliveryState(
            chat_id=chat_id,
            last_snapshot=snapshot,
            last_sent_at=last_sent_at,
            last_message_text=last_message_text,
            last_error=last_error,
        )

    def load_update_offset(self):
        return None

    def save_update_offset(self, next_offset: int) -> None:
        return None


class FakeCityDirectory:
    def list_cities(self):
        return ("Евпатория",)


class SchedulerTests(unittest.TestCase):
    def test_delivery_due_uses_standard_interval_for_all_subscribers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            subscriber = Subscriber(chat_id=777, city="Евпатория", fuel_codes=("ai92",), interval_seconds=1800)
            subscriber_store = FakeSubscriberStore([subscriber])
            runner = SubscriberMonitorRunner(
                settings=settings,
                client=FakeClient(),
                parser=FakeParser([build_station(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)]),
                state_store=MonitorStateStore(settings.state_file),
                subscriber_store=subscriber_store,
                bot=FakeBot(),
                telegram_api=FakeTelegramApi(),
                city_directory=FakeCityDirectory(),
            )
            due_at = datetime.now(timezone.utc) - timedelta(seconds=settings.default_subscription_interval_seconds + 1)

            is_due = runner._is_delivery_due(
                subscriber=subscriber,
                delivery_state=DeliveryState(chat_id=777, last_sent_at=due_at.isoformat()),
                now=datetime.now(timezone.utc),
            )

            self.assertTrue(is_due)

    def test_initial_cycle_sends_initial_notification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            subscriber_store = FakeSubscriberStore(
                [Subscriber(chat_id=777, city="Евпатория", fuel_codes=("ai92",), interval_seconds=300)]
            )
            telegram_api = FakeTelegramApi()
            runner = SubscriberMonitorRunner(
                settings=settings,
                client=FakeClient(),
                parser=FakeParser([build_station(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)]),
                state_store=MonitorStateStore(settings.state_file),
                subscriber_store=subscriber_store,
                bot=FakeBot(),
                telegram_api=telegram_api,
                city_directory=FakeCityDirectory(),
            )

            result = runner.run_cycle(force_delivery=False)

            self.assertEqual(result.notifications_sent, 1)
            self.assertIn("стартовый снимок", telegram_api.messages[0][1].lower())

    def test_unchanged_snapshot_sends_heartbeat_when_interval_is_due(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            subscriber = Subscriber(chat_id=777, city="Евпатория", fuel_codes=("ai92",), interval_seconds=300)
            subscriber_store = FakeSubscriberStore([subscriber])
            old_sent_at = (datetime.now(timezone.utc) - timedelta(seconds=901)).isoformat()
            runner = SubscriberMonitorRunner(
                settings=settings,
                client=FakeClient(),
                parser=FakeParser([build_station(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)]),
                state_store=MonitorStateStore(settings.state_file),
                subscriber_store=subscriber_store,
                bot=FakeBot(),
                telegram_api=FakeTelegramApi(),
                city_directory=FakeCityDirectory(),
            )

            runner.run_cycle(force_delivery=False)
            first_snapshot = subscriber_store.get_delivery_state(777).last_snapshot
            subscriber_store.save_delivery_state(777, first_snapshot, old_sent_at)
            runner.telegram_api.messages.clear()

            result = runner.run_cycle(force_delivery=False)

            self.assertEqual(result.notifications_sent, 1)
            self.assertIn("текущий статус", runner.telegram_api.messages[0][1].lower())

    def test_changed_snapshot_sends_change_notification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            subscriber_store = FakeSubscriberStore(
                [Subscriber(chat_id=777, city="Евпатория", fuel_codes=("ai92",), interval_seconds=300)]
            )
            telegram_api = FakeTelegramApi()
            runner = SubscriberMonitorRunner(
                settings=settings,
                client=FakeClient(),
                parser=FakeParser([build_station(FuelStatus.UNAVAILABLE, FuelStatus.UNAVAILABLE)]),
                state_store=MonitorStateStore(settings.state_file),
                subscriber_store=subscriber_store,
                bot=FakeBot(),
                telegram_api=telegram_api,
                city_directory=FakeCityDirectory(),
            )

            runner.run_cycle(force_delivery=False)
            previous_snapshot = subscriber_store.get_delivery_state(777).last_snapshot
            old_sent_at = (datetime.now(timezone.utc) - timedelta(seconds=901)).isoformat()
            subscriber_store.save_delivery_state(777, previous_snapshot, old_sent_at)
            runner.parser = FakeParser([build_station(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)])
            telegram_api.messages.clear()

            result = runner.run_cycle(force_delivery=False)

            self.assertEqual(result.notifications_sent, 1)
            self.assertIn("появилось топливо", telegram_api.messages[0][1].lower())
            self.assertIn("сейчас доступно: аи-92", telegram_api.messages[0][1].lower())

    def test_unavailable_station_is_excluded_from_subscriber_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            subscriber_store = FakeSubscriberStore(
                [Subscriber(chat_id=777, city="Евпатория", fuel_codes=("ai92",), interval_seconds=300)]
            )
            telegram_api = FakeTelegramApi()
            runner = SubscriberMonitorRunner(
                settings=settings,
                client=FakeClient(),
                parser=FakeParser([build_station(FuelStatus.UNAVAILABLE, FuelStatus.UNAVAILABLE)]),
                state_store=MonitorStateStore(settings.state_file),
                subscriber_store=subscriber_store,
                bot=FakeBot(),
                telegram_api=telegram_api,
                city_directory=FakeCityDirectory(),
            )

            runner.run_cycle(force_delivery=False)

            self.assertIn("доступных АЗС нет", telegram_api.messages[0][1])
            saved_snapshot = subscriber_store.get_delivery_state(777).last_snapshot
            self.assertEqual(saved_snapshot.stations, [])

    def test_force_delivery_sends_current_status_instead_of_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            subscriber_store = FakeSubscriberStore(
                [Subscriber(chat_id=777, city="Евпатория", fuel_codes=("ai92",), interval_seconds=300)]
            )
            telegram_api = FakeTelegramApi()
            runner = SubscriberMonitorRunner(
                settings=settings,
                client=FakeClient(),
                parser=FakeParser([build_station(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)]),
                state_store=MonitorStateStore(settings.state_file),
                subscriber_store=subscriber_store,
                bot=FakeBot(),
                telegram_api=telegram_api,
                city_directory=FakeCityDirectory(),
            )

            runner.run_cycle(force_delivery=False)
            telegram_api.messages.clear()

            result = runner.run_cycle(force_delivery=True)

            self.assertEqual(result.notifications_sent, 1)
            self.assertIn("текущий статус", telegram_api.messages[0][1].lower())

    def test_duplicate_heartbeat_message_is_not_sent_twice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            subscriber = Subscriber(chat_id=777, city="Евпатория", fuel_codes=("ai92",), interval_seconds=300)
            subscriber_store = FakeSubscriberStore([subscriber])
            telegram_api = FakeTelegramApi()
            runner = SubscriberMonitorRunner(
                settings=settings,
                client=FakeClient(),
                parser=FakeParser([build_station(FuelStatus.AVAILABLE, FuelStatus.UNAVAILABLE)]),
                state_store=MonitorStateStore(settings.state_file),
                subscriber_store=subscriber_store,
                bot=FakeBot(),
                telegram_api=telegram_api,
                city_directory=FakeCityDirectory(),
            )

            runner.run_cycle(force_delivery=False)
            first_snapshot = subscriber_store.get_delivery_state(777).last_snapshot
            old_sent_at = (datetime.now(timezone.utc) - timedelta(seconds=901)).isoformat()
            subscriber_store.save_delivery_state(777, first_snapshot, old_sent_at)
            telegram_api.messages.clear()

            first_heartbeat_result = runner.run_cycle(force_delivery=False)

            self.assertEqual(first_heartbeat_result.notifications_sent, 1)
            self.assertIn("текущий статус", telegram_api.messages[0][1].lower())

            heartbeat_snapshot = subscriber_store.get_delivery_state(777).last_snapshot
            subscriber_store.save_delivery_state(
                777,
                heartbeat_snapshot,
                old_sent_at,
                last_message_text=telegram_api.messages[0][1],
            )
            telegram_api.messages.clear()

            second_heartbeat_result = runner.run_cycle(force_delivery=False)

            self.assertEqual(second_heartbeat_result.notifications_sent, 0)
            self.assertEqual(telegram_api.messages, [])


if __name__ == "__main__":
    unittest.main()
