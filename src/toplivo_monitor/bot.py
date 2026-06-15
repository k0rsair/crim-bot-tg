from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence

from .city_directory import CityDirectory
from .config import RuntimeSettings
from .message_builder import FUEL_LABELS
from .subscriber_store import ConversationState, Subscriber, SubscriberStore
from .telegram_api import TelegramApiError, TelegramBotApi


LOGGER = logging.getLogger(__name__)
CITY_PAGE_SIZE = 8


@dataclass(frozen=True)
class BotPollResult:
    processed_updates: int = 0
    new_subscriptions: int = 0


class TelegramSubscriptionBot:
    def __init__(
        self,
        settings: RuntimeSettings,
        api: TelegramBotApi,
        subscriber_store: SubscriberStore,
        city_directory: CityDirectory,
    ) -> None:
        self.settings = settings
        self.api = api
        self.subscriber_store = subscriber_store
        self.city_directory = city_directory

    def poll_updates(self, timeout_seconds: int) -> BotPollResult:
        offset = self.subscriber_store.load_update_offset()
        updates = self.api.get_updates(offset=offset, timeout_seconds=timeout_seconds)
        if not updates:
            return BotPollResult()

        new_subscriptions = 0
        for update in updates:
            try:
                if self._handle_update(update):
                    new_subscriptions += 1
            except Exception as error:
                LOGGER.error(
                    "[bot.TelegramSubscriptionBot.poll_updates] Failed to process Telegram update",
                    extra={"update_id": update.get("update_id"), "error": str(error)},
                )

        max_update_id = max(int(update["update_id"]) for update in updates)
        self.subscriber_store.save_update_offset(max_update_id + 1)
        LOGGER.info(
            "[bot.TelegramSubscriptionBot.poll_updates] Telegram updates processed",
            extra={"processed_updates": len(updates), "new_subscriptions": new_subscriptions},
        )
        return BotPollResult(processed_updates=len(updates), new_subscriptions=new_subscriptions)

    def _handle_update(self, update: Dict[str, Any]) -> bool:
        if "message" in update:
            return self._handle_message(update["message"])
        if "callback_query" in update:
            return self._handle_callback_query(update["callback_query"])
        LOGGER.warning(
            "[bot.TelegramSubscriptionBot._handle_update] Unsupported update payload received",
            extra={"keys": sorted(update)},
        )
        return False

    def _handle_message(self, message: Dict[str, Any]) -> bool:
        chat_id = int(message["chat"]["id"])
        text = str(message.get("text", "")).strip()
        conversation = self.subscriber_store.get_conversation(chat_id)
        if text.startswith("/start") or text.startswith("/subscribe"):
            self._begin_subscription(chat_id)
            return False
        if text.startswith("/unsubscribe"):
            self.subscriber_store.deactivate_subscriber(chat_id)
            self.subscriber_store.clear_conversation(chat_id)
            self.api.send_message(chat_id, "Подписка отключена. Чтобы подписаться заново, используйте /subscribe.")
            return False
        if text.startswith("/settings"):
            self._send_settings(chat_id)
            return False

        if conversation is not None and conversation.stage == "awaiting_city":
            return self._handle_city_input(chat_id, text, conversation)

        self.api.send_message(
            chat_id,
            "Я помогаю подписаться на наличие топлива.\n\nИспользуйте /subscribe, чтобы выбрать город и марки топлива.",
        )
        return False

    def _handle_callback_query(self, callback_query: Dict[str, Any]) -> bool:
        callback_id = str(callback_query["id"])
        data = str(callback_query.get("data", ""))
        message = callback_query.get("message") or {}
        chat_id = int(message.get("chat", {}).get("id"))
        message_id = int(message.get("message_id", 0))
        user_payload = callback_query.get("from") or {}
        conversation = self.subscriber_store.get_conversation(chat_id)

        if data.startswith("fuel:"):
            self._answer_callback_query_safely(callback_id)
            return self._handle_fuel_callback(chat_id, message_id, data, conversation, user_payload)

        if data.startswith("city:"):
            self._answer_callback_query_safely(callback_id)
            return self._handle_city_callback(chat_id, message_id, data, conversation)

        if data == "settings:resubscribe":
            self._answer_callback_query_safely(callback_id)
            self._begin_subscription(chat_id)
            return False

        if data == "settings:unsubscribe":
            self._answer_callback_query_safely(callback_id)
            self.subscriber_store.deactivate_subscriber(chat_id)
            self.subscriber_store.clear_conversation(chat_id)
            self.api.edit_message_text(
                chat_id,
                message_id,
                "Подписка отключена. Чтобы подписаться заново, используйте /subscribe.",
            )
            return False

        self._answer_callback_query_safely(
            callback_id,
            text="Кнопка устарела, начните заново через /subscribe.",
        )
        LOGGER.warning(
            "[bot.TelegramSubscriptionBot._handle_callback_query] Unsupported callback payload received",
            extra={"data": data},
        )
        return False

    def _answer_callback_query_safely(self, callback_id: str, text: str = "") -> None:
        try:
            self.api.answer_callback_query(callback_id, text=text)
        except TelegramApiError as error:
            LOGGER.warning(
                "[bot.TelegramSubscriptionBot._answer_callback_query_safely] Failed to answer callback query",
                extra={"callback_query_id": callback_id, "error": str(error)},
            )

    def _begin_subscription(self, chat_id: int) -> None:
        existing = self.subscriber_store.get_subscriber(chat_id)
        conversation = ConversationState(
            chat_id=chat_id,
            stage="awaiting_city",
            draft_city=existing.city if existing is not None else "",
            draft_fuels=existing.fuel_codes if existing is not None else (),
            draft_interval_seconds=self.settings.default_subscription_interval_seconds,
        )
        self.subscriber_store.save_conversation(conversation)
        self.api.send_message(
            chat_id,
            self._build_city_prompt(existing.city if existing is not None else ""),
            reply_markup=self._build_city_keyboard(
                selected_city=conversation.draft_city,
                page_index=self._find_city_page(conversation.draft_city),
            ),
        )

    def _handle_city_input(self, chat_id: int, text: str, conversation: ConversationState) -> bool:
        lookup = self.city_directory.resolve_user_input(text)
        if lookup.city is None:
            self.api.send_message(
                chat_id,
                self._build_city_error_message(text, lookup.suggestions),
                reply_markup=self._build_city_keyboard(
                    selected_city=conversation.draft_city,
                    page_index=self._find_city_page(conversation.draft_city),
                ),
            )
            LOGGER.warning(
                "[bot.TelegramSubscriptionBot._handle_city_input] User entered invalid city",
                extra={"chat_id": chat_id, "raw_city": text, "suggestions": list(lookup.suggestions)},
            )
            return False

        return self._advance_to_fuel_selection(chat_id, lookup.city, conversation)

    def _handle_city_callback(
        self,
        chat_id: int,
        message_id: int,
        data: str,
        conversation: Optional[ConversationState],
    ) -> bool:
        if conversation is None or conversation.stage != "awaiting_city":
            self.api.send_message(chat_id, "Настройка устарела. Начните заново через /subscribe.")
            return False

        if data.startswith("city:page:"):
            page_index = self._parse_callback_index(data, prefix="city:page:")
            if page_index is None:
                self.api.send_message(chat_id, "Не удалось открыть страницу городов. Начните заново через /subscribe.")
                return False
            self.api.edit_message_text(
                chat_id,
                message_id,
                self._build_city_prompt(conversation.draft_city),
                reply_markup=self._build_city_keyboard(
                    selected_city=conversation.draft_city,
                    page_index=page_index,
                ),
            )
            return False

        city_index = self._parse_callback_index(data, prefix="city:select:")
        if city_index is None:
            self.api.send_message(chat_id, "Не удалось выбрать город. Начните заново через /subscribe.")
            return False

        cities = self.city_directory.list_cities()
        if city_index < 0 or city_index >= len(cities):
            self.api.send_message(chat_id, "Выбранный город больше недоступен. Начните заново через /subscribe.")
            return False

        return self._advance_to_fuel_selection(chat_id, cities[city_index], conversation, message_id=message_id)

    def _advance_to_fuel_selection(
        self,
        chat_id: int,
        city: str,
        conversation: ConversationState,
        message_id: Optional[int] = None,
    ) -> bool:
        updated = ConversationState(
            chat_id=chat_id,
            stage="awaiting_fuels",
            draft_city=city,
            draft_fuels=conversation.draft_fuels,
            draft_interval_seconds=self.settings.default_subscription_interval_seconds,
        )
        self.subscriber_store.save_conversation(updated)
        if message_id is None:
            self.api.send_message(
                chat_id,
                self._build_fuel_prompt(updated),
                reply_markup=self._build_fuel_keyboard(updated.draft_fuels),
            )
        else:
            self.api.edit_message_text(
                chat_id,
                message_id,
                self._build_fuel_prompt(updated),
                reply_markup=self._build_fuel_keyboard(updated.draft_fuels),
            )
        return False

    def _handle_fuel_callback(
        self,
        chat_id: int,
        message_id: int,
        data: str,
        conversation: Optional[ConversationState],
        user_payload: Dict[str, Any],
    ) -> bool:
        if conversation is None or conversation.stage != "awaiting_fuels":
            self.api.send_message(chat_id, "Настройка устарела. Начните заново через /subscribe.")
            return False

        if data == "fuel:done":
            if not conversation.draft_fuels:
                self.api.send_message(chat_id, "Выберите хотя бы одну марку топлива.")
                return False
            subscriber = Subscriber(
                chat_id=chat_id,
                city=conversation.draft_city,
                fuel_codes=tuple(sorted(conversation.draft_fuels)),
                interval_seconds=self.settings.default_subscription_interval_seconds,
                is_active=True,
                username=str(user_payload.get("username") or ""),
                full_name=self._compose_full_name(user_payload),
            )
            self.subscriber_store.upsert_subscriber(subscriber)
            self.subscriber_store.clear_conversation(chat_id)
            self.api.edit_message_text(
                chat_id,
                message_id,
                self._build_subscription_saved_message(subscriber),
                reply_markup=self._build_settings_keyboard(),
            )
            return True

        fuel_code = data.split(":", 1)[1]
        current_fuels = list(conversation.draft_fuels)
        if fuel_code in current_fuels:
            current_fuels.remove(fuel_code)
        else:
            current_fuels.append(fuel_code)
        updated = ConversationState(
            chat_id=chat_id,
            stage="awaiting_fuels",
            draft_city=conversation.draft_city,
            draft_fuels=tuple(sorted(current_fuels)),
            draft_interval_seconds=self.settings.default_subscription_interval_seconds,
        )
        self.subscriber_store.save_conversation(updated)
        self.api.edit_message_text(
            chat_id,
            message_id,
            self._build_fuel_prompt(updated),
            reply_markup=self._build_fuel_keyboard(updated.draft_fuels),
        )
        return False

    def _send_settings(self, chat_id: int) -> None:
        subscriber = self.subscriber_store.get_subscriber(chat_id)
        if subscriber is None or not subscriber.is_active:
            self.api.send_message(
                chat_id,
                "Активной подписки пока нет.\n\nИспользуйте /subscribe, чтобы выбрать город и марки топлива.",
            )
            return
        self.api.send_message(
            chat_id,
            self._build_subscription_saved_message(subscriber),
            reply_markup=self._build_settings_keyboard(),
        )

    def _build_city_prompt(self, current_city: str) -> str:
        if current_city:
            return "\n".join(
                [
                    "Выберите город кнопкой ниже или отправьте его название сообщением.",
                    "",
                    "Сейчас выбран: {0}".format(current_city),
                ]
            )
        return "Выберите город кнопкой ниже или отправьте его название сообщением."

    def _build_city_error_message(self, raw_city: str, suggestions: Sequence[str]) -> str:
        lines = ["Город «{0}» не найден.".format(raw_city)]
        if suggestions:
            lines.append("Возможно, вы имели в виду: {0}".format(", ".join(suggestions)))
        lines.append("Попробуйте еще раз или выберите город кнопкой ниже.")
        return "\n".join(lines)

    def _build_city_keyboard(self, selected_city: str, page_index: int) -> Dict[str, Any]:
        cities = self.city_directory.list_cities()
        if not cities:
            return {"inline_keyboard": []}

        total_pages = max((len(cities) - 1) // CITY_PAGE_SIZE + 1, 1)
        safe_page_index = min(max(page_index, 0), total_pages - 1)
        start = safe_page_index * CITY_PAGE_SIZE
        end = start + CITY_PAGE_SIZE
        page_cities = cities[start:end]

        keyboard = []
        row = []
        for offset, city in enumerate(page_cities, start=start):
            marker = "☑ " if city == selected_city else ""
            row.append(
                {
                    "text": "{0}{1}".format(marker, city),
                    "callback_data": "city:select:{0}".format(offset),
                }
            )
            if len(row) == 2:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)

        pagination_row = []
        if safe_page_index > 0:
            pagination_row.append({"text": "← Назад", "callback_data": "city:page:{0}".format(safe_page_index - 1)})
        if total_pages > 1:
            pagination_row.append(
                {
                    "text": "{0}/{1}".format(safe_page_index + 1, total_pages),
                    "callback_data": "city:page:{0}".format(safe_page_index),
                }
            )
        if safe_page_index < total_pages - 1:
            pagination_row.append({"text": "Далее →", "callback_data": "city:page:{0}".format(safe_page_index + 1)})
        if pagination_row:
            keyboard.append(pagination_row)
        return {"inline_keyboard": keyboard}

    def _build_fuel_prompt(self, conversation: ConversationState) -> str:
        selected_labels = [FUEL_LABELS.get(fuel_code, fuel_code) for fuel_code in conversation.draft_fuels]
        if not selected_labels:
            selected_text = "пока ничего не выбрано"
        else:
            selected_text = ", ".join(selected_labels)
        return "\n".join(
            [
                "Город: {0}".format(conversation.draft_city),
                "Выберите марки топлива и нажмите «Готово».",
                "Сейчас выбрано: {0}".format(selected_text),
            ]
        )

    def _build_subscription_saved_message(self, subscriber: Subscriber) -> str:
        return "\n".join(
            [
                "Подписка сохранена.",
                "Город: {0}".format(subscriber.city),
                "Топливо: {0}".format(", ".join(FUEL_LABELS.get(code, code) for code in subscriber.fuel_codes)),
                "Интервал: стандартный ({0})".format(self._format_interval(self.settings.default_subscription_interval_seconds)),
                "",
                "Первый отчет придет в ближайший цикл мониторинга.",
            ]
        ).strip()

    def _build_fuel_keyboard(self, selected_fuels: Sequence[str]) -> Dict[str, Any]:
        selected = set(selected_fuels)
        keyboard = []
        current_row = []
        for fuel_code in self.settings.monitored_categories:
            label = FUEL_LABELS.get(fuel_code, fuel_code)
            marker = "☑" if fuel_code in selected else "☐"
            current_row.append({"text": "{0} {1}".format(marker, label), "callback_data": "fuel:{0}".format(fuel_code)})
            if len(current_row) == 2:
                keyboard.append(current_row)
                current_row = []
        if current_row:
            keyboard.append(current_row)
        keyboard.append([{"text": "Готово", "callback_data": "fuel:done"}])
        return {"inline_keyboard": keyboard}

    def _build_settings_keyboard(self) -> Dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "Изменить подписку", "callback_data": "settings:resubscribe"},
                    {"text": "Отключить", "callback_data": "settings:unsubscribe"},
                ]
            ]
        }

    def _format_interval(self, interval_seconds: int) -> str:
        if interval_seconds % 3600 == 0:
            hours = interval_seconds // 3600
            return "{0} ч".format(hours)
        return "{0} мин".format(interval_seconds // 60)

    def _find_city_page(self, city: str) -> int:
        if not city:
            return 0
        cities = self.city_directory.list_cities()
        try:
            city_index = cities.index(city)
        except ValueError:
            return 0
        return city_index // CITY_PAGE_SIZE

    def _parse_callback_index(self, data: str, prefix: str) -> Optional[int]:
        if not data.startswith(prefix):
            return None
        raw_value = data[len(prefix) :]
        try:
            return int(raw_value)
        except ValueError:
            LOGGER.warning(
                "[bot.TelegramSubscriptionBot._parse_callback_index] Failed to parse callback index",
                extra={"data": data, "prefix": prefix},
            )
            return None

    def _compose_full_name(self, user_payload: Dict[str, Any]) -> str:
        parts = [str(user_payload.get("first_name") or "").strip(), str(user_payload.get("last_name") or "").strip()]
        return " ".join(part for part in parts if part)
