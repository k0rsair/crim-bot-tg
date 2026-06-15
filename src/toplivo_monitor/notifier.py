from __future__ import annotations

import json
import logging
import time
from typing import Optional
from urllib import error, parse, request

from .config import RuntimeSettings


LOGGER = logging.getLogger(__name__)


class TelegramNotificationError(RuntimeError):
    """Raised when the Telegram Bot API call fails."""


class TelegramNotifier:
    def __init__(self, settings: RuntimeSettings) -> None:
        self.settings = settings

    def send_text(self, message: str, message_type: str) -> None:
        preview = message[:120]
        LOGGER.info(
            "[notifier.TelegramNotifier.send_text] Sending Telegram message",
            extra={
                "message_type": message_type,
                "chat_id": self.settings.telegram_chat_id,
                "message_length": len(message),
            },
        )
        LOGGER.debug(
            "[notifier.TelegramNotifier.send_text] Telegram payload preview",
            extra={
                "message_type": message_type,
                "preview": preview,
                "dry_run": self.settings.dry_run,
            },
        )
        if self.settings.dry_run:
            LOGGER.warning(
                "[notifier.TelegramNotifier.send_text] Dry-run enabled; skipping Telegram API call",
                extra={"message_type": message_type},
            )
            return

        payload = parse.urlencode(
            {
                "chat_id": self.settings.telegram_chat_id,
                "text": message,
                "disable_web_page_preview": "true",
            }
        ).encode("utf-8")
        url = "https://api.telegram.org/bot{0}/sendMessage".format(self.settings.telegram_bot_token)
        started_at = time.monotonic()
        req = request.Request(url, data=payload, method="POST")
        try:
            with request.urlopen(req, timeout=self.settings.request_timeout_seconds) as response:
                raw_response = response.read().decode("utf-8", errors="replace")
        except error.URLError as err:
            LOGGER.error(
                "[notifier.TelegramNotifier.send_text] Telegram API request failed",
                extra={"message_type": message_type, "error": str(err)},
            )
            raise TelegramNotificationError("Telegram API request failed") from err

        elapsed = time.monotonic() - started_at
        try:
            decoded = json.loads(raw_response)
        except json.JSONDecodeError as err:
            LOGGER.error(
                "[notifier.TelegramNotifier.send_text] Telegram API returned non-JSON response",
                extra={
                    "message_type": message_type,
                    "elapsed_seconds": round(elapsed, 3),
                },
            )
            raise TelegramNotificationError("Telegram API returned non-JSON response") from err

        if not decoded.get("ok", False):
            LOGGER.error(
                "[notifier.TelegramNotifier.send_text] Telegram API returned an application error",
                extra={
                    "message_type": message_type,
                    "elapsed_seconds": round(elapsed, 3),
                    "response": decoded,
                },
            )
            raise TelegramNotificationError("Telegram API returned an error")

        LOGGER.info(
            "[notifier.TelegramNotifier.send_text] Telegram message sent",
            extra={
                "message_type": message_type,
                "elapsed_seconds": round(elapsed, 3),
            },
        )
