from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from toplivo_monitor.bot import TelegramSubscriptionBot
from toplivo_monitor.city_directory import CityDirectory
from toplivo_monitor.config import RuntimeSettings
from toplivo_monitor.subscriber_store import SQLiteSubscriberStore
from toplivo_monitor.telegram_api import TelegramApiError


def build_settings(tmp_path: Path) -> RuntimeSettings:
    state_dir = tmp_path / "state"
    profile_dir = tmp_path / "profile"
    geojson_path = tmp_path / "cities.geojson"
    geojson_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    return RuntimeSettings(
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


class FakeTelegramApi:
    def __init__(self, batches=None, fail_answer_callback_queries=None) -> None:
        self.batches = list(batches or [])
        self.fail_answer_callback_queries = list(fail_answer_callback_queries or [])
        self.sent_messages = []
        self.edited_messages = []
        self.answered_callbacks = []

    def get_updates(self, offset, timeout_seconds):
        if not self.batches:
            return []
        return self.batches.pop(0)

    def send_message(self, chat_id, text, reply_markup=None):
        self.sent_messages.append((chat_id, text, reply_markup))
        return {"message_id": len(self.sent_messages)}

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
        self.edited_messages.append((chat_id, message_id, text, reply_markup))
        return {"message_id": message_id}

    def answer_callback_query(self, callback_query_id, text=""):
        if self.fail_answer_callback_queries:
            raise TelegramApiError(self.fail_answer_callback_queries.pop(0))
        self.answered_callbacks.append((callback_query_id, text))


class BotTests(unittest.TestCase):
    def test_subscription_flow_creates_active_subscriber(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            store = SQLiteSubscriberStore(settings.subscription_db_file)
            api = FakeTelegramApi(
                batches=[
                    [
                        {"update_id": 1, "message": {"chat": {"id": 777}, "text": "/subscribe"}},
                    ],
                    [
                        {
                            "update_id": 2,
                            "callback_query": {
                                "id": "cb-city-1",
                                "data": "city:select:0",
                                "message": {"chat": {"id": 777}, "message_id": 10},
                                "from": {"id": 777, "first_name": "Ivan"},
                            },
                        }
                    ],
                    [
                        {
                            "update_id": 3,
                            "callback_query": {
                                "id": "cb-1",
                                "data": "fuel:ai92",
                                "message": {"chat": {"id": 777}, "message_id": 10},
                                "from": {"id": 777, "first_name": "Ivan"},
                            },
                        }
                    ],
                    [
                        {
                            "update_id": 4,
                            "callback_query": {
                                "id": "cb-2",
                                "data": "fuel:done",
                                "message": {"chat": {"id": 777}, "message_id": 10},
                                "from": {"id": 777, "first_name": "Ivan", "username": "ivan77"},
                            },
                        }
                    ],
                ]
            )
            bot = TelegramSubscriptionBot(
                settings=settings,
                api=api,
                subscriber_store=store,
                city_directory=CityDirectory(("Евпатория", "Саки")),
            )

            self.assertEqual(bot.poll_updates(timeout_seconds=0).processed_updates, 1)
            self.assertEqual(bot.poll_updates(timeout_seconds=0).processed_updates, 1)
            self.assertEqual(bot.poll_updates(timeout_seconds=0).processed_updates, 1)
            result = bot.poll_updates(timeout_seconds=0)

            subscriber = store.get_subscriber(777)
            self.assertIsNotNone(subscriber)
            self.assertEqual(result.new_subscriptions, 1)
            self.assertEqual(subscriber.city, "Евпатория")
            self.assertEqual(subscriber.fuel_codes, ("ai92",))
            self.assertEqual(subscriber.interval_seconds, settings.default_subscription_interval_seconds)
            self.assertTrue(subscriber.is_active)

            first_message = api.sent_messages[0]
            self.assertIn("Выберите город", first_message[1])
            self.assertIsNotNone(first_message[2])

    def test_invalid_city_returns_suggestions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            store = SQLiteSubscriberStore(settings.subscription_db_file)
            api = FakeTelegramApi(
                batches=[
                    [{"update_id": 1, "message": {"chat": {"id": 777}, "text": "/subscribe"}}],
                    [{"update_id": 2, "message": {"chat": {"id": 777}, "text": "Евпатори"}}],
                ]
            )
            bot = TelegramSubscriptionBot(
                settings=settings,
                api=api,
                subscriber_store=store,
                city_directory=CityDirectory(("Евпатория", "Саки")),
            )

            bot.poll_updates(timeout_seconds=0)
            bot.poll_updates(timeout_seconds=0)

            self.assertIn("не найден", api.sent_messages[-1][1].lower())
            self.assertIn("Евпатория", api.sent_messages[-1][1])
            self.assertIsNotNone(api.sent_messages[-1][2])

    def test_fuel_keyboard_includes_ai100_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            store = SQLiteSubscriberStore(settings.subscription_db_file)
            api = FakeTelegramApi()
            bot = TelegramSubscriptionBot(
                settings=settings,
                api=api,
                subscriber_store=store,
                city_directory=CityDirectory(("Евпатория",)),
            )

            keyboard = bot._build_fuel_keyboard(selected_fuels=("ai100",))
            flat_buttons = [button for row in keyboard["inline_keyboard"] for button in row]

            self.assertTrue(any(button["callback_data"] == "fuel:ai100" for button in flat_buttons))
            self.assertTrue(any(button["text"] == "☑ 100" for button in flat_buttons))

    def test_city_keyboard_includes_pagination_controls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            store = SQLiteSubscriberStore(settings.subscription_db_file)
            api = FakeTelegramApi()
            bot = TelegramSubscriptionBot(
                settings=settings,
                api=api,
                subscriber_store=store,
                city_directory=CityDirectory(
                    (
                        "Алушта",
                        "Армянск",
                        "Бахчисарай",
                        "Белогорск",
                        "Джанкой",
                        "Евпатория",
                        "Керчь",
                        "Красноперекопск",
                        "Саки",
                    )
                ),
            )

            keyboard = bot._build_city_keyboard(selected_city="Евпатория", page_index=0)
            flat_buttons = [button for row in keyboard["inline_keyboard"] for button in row]

            self.assertTrue(any(button["callback_data"] == "city:page:1" for button in flat_buttons))
            self.assertTrue(any(button["text"] == "☑ Евпатория" for button in flat_buttons))

    def test_stale_callback_query_does_not_break_fuel_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            settings = build_settings(Path(tmp_dir))
            store = SQLiteSubscriberStore(settings.subscription_db_file)
            api = FakeTelegramApi(
                batches=[
                    [{"update_id": 1, "message": {"chat": {"id": 777}, "text": "/subscribe"}}],
                    [
                        {
                            "update_id": 2,
                            "callback_query": {
                                "id": "cb-city-1",
                                "data": "city:select:0",
                                "message": {"chat": {"id": 777}, "message_id": 10},
                                "from": {"id": 777, "first_name": "Ivan"},
                            },
                        }
                    ],
                    [
                        {
                            "update_id": 3,
                            "callback_query": {
                                "id": "cb-stale",
                                "data": "fuel:ai92",
                                "message": {"chat": {"id": 777}, "message_id": 10},
                                "from": {"id": 777, "first_name": "Ivan"},
                            },
                        }
                    ],
                ],
                fail_answer_callback_queries=[
                    "Telegram API HTTP error 400: Bad Request | {\"ok\":false,\"error_code\":400,\"description\":\"Bad Request: query is too old and response timeout expired or query ID is invalid\"}"
                ],
            )
            bot = TelegramSubscriptionBot(
                settings=settings,
                api=api,
                subscriber_store=store,
                city_directory=CityDirectory(("Евпатория", "Саки")),
            )

            bot.poll_updates(timeout_seconds=0)
            bot.poll_updates(timeout_seconds=0)
            result = bot.poll_updates(timeout_seconds=0)

            conversation = store.get_conversation(777)
            self.assertEqual(result.processed_updates, 1)
            self.assertIsNotNone(conversation)
            self.assertEqual(conversation.stage, "awaiting_fuels")
            self.assertEqual(conversation.draft_fuels, ("ai92",))
            self.assertGreaterEqual(len(api.edited_messages), 2)


if __name__ == "__main__":
    unittest.main()
