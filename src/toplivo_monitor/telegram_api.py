from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional
from urllib import error, parse, request

from .config import RuntimeSettings


LOGGER = logging.getLogger(__name__)
MAX_TELEGRAM_MESSAGE_LENGTH = 4000


class TelegramApiError(RuntimeError):
    """Raised when the Telegram Bot API call fails."""


class TelegramBotApi:
    def __init__(self, settings: RuntimeSettings) -> None:
        self.settings = settings
        self.base_url = "https://api.telegram.org/bot{0}".format(settings.telegram_bot_token)

    def get_updates(self, offset: Optional[int], timeout_seconds: int) -> List[Dict[str, Any]]:
        if self.settings.dry_run:
            LOGGER.warning(
                "[telegram_api.TelegramBotApi.get_updates] Dry-run enabled; returning no updates",
                extra={"timeout_seconds": timeout_seconds},
            )
            return []
        payload: Dict[str, Any] = {
            "timeout": timeout_seconds,
            "allowed_updates": json.dumps(["message", "callback_query"], ensure_ascii=False),
        }
        if offset is not None:
            payload["offset"] = offset
        response = self._call("getUpdates", payload)
        return list(response.get("result", []))

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if self.settings.dry_run:
            LOGGER.warning(
                "[telegram_api.TelegramBotApi.send_message] Dry-run enabled; skipping sendMessage",
                extra={"chat_id": chat_id, "message_preview": text[:120]},
            )
            return {"message_id": 0}
        chunks = _split_message_chunks(text, limit=MAX_TELEGRAM_MESSAGE_LENGTH)
        last_result: Dict[str, Any] = {}
        for index, chunk in enumerate(chunks, start=1):
            payload: Dict[str, Any] = {
                "chat_id": str(chat_id),
                "text": chunk,
                "disable_web_page_preview": "true",
            }
            if reply_markup is not None and index == len(chunks):
                payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
            LOGGER.debug(
                "[telegram_api.TelegramBotApi.send_message] Sending message chunk",
                extra={"chat_id": chat_id, "chunk_index": index, "chunk_count": len(chunks), "chunk_length": len(chunk)},
            )
            last_result = self._call("sendMessage", payload).get("result", {})
        return last_result

    def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": str(message_id),
            "text": text,
            "disable_web_page_preview": "true",
        }
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        if self.settings.dry_run:
            LOGGER.warning(
                "[telegram_api.TelegramBotApi.edit_message_text] Dry-run enabled; skipping editMessageText",
                extra={"chat_id": chat_id, "message_id": message_id, "message_preview": text[:120]},
            )
            return {"message_id": message_id}
        return self._call("editMessageText", payload).get("result", {})

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> None:
        payload: Dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        if self.settings.dry_run:
            LOGGER.debug(
                "[telegram_api.TelegramBotApi.answer_callback_query] Dry-run enabled; skipping answerCallbackQuery",
                extra={"callback_query_id": callback_query_id, "text": text},
            )
            return
        self._call("answerCallbackQuery", payload)

    def _call(self, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        LOGGER.debug(
            "[telegram_api.TelegramBotApi._call] Calling Telegram Bot API",
            extra={"method": method, "payload_keys": sorted(payload)},
        )
        encoded_payload = parse.urlencode(payload).encode("utf-8")
        url = "{0}/{1}".format(self.base_url, method)
        started_at = time.monotonic()
        req = request.Request(url, data=encoded_payload, method="POST")
        try:
            with request.urlopen(req, timeout=self.settings.request_timeout_seconds) as response:
                raw_response = response.read().decode("utf-8", errors="replace")
        except error.HTTPError as err:
            try:
                error_body = err.read().decode("utf-8", errors="replace")
            except Exception:
                error_body = ""
            LOGGER.error(
                "[telegram_api.TelegramBotApi._call] Telegram API HTTP error",
                extra={"method": method, "status": err.code, "reason": err.reason, "error_body": error_body},
            )
            raise TelegramApiError(
                "Telegram API HTTP error {0}: {1}{2}".format(
                    err.code,
                    err.reason,
                    " | {0}".format(error_body) if error_body else "",
                )
            ) from err
        except error.URLError as err:
            LOGGER.error(
                "[telegram_api.TelegramBotApi._call] Telegram API request failed",
                extra={"method": method, "error": str(err)},
            )
            raise TelegramApiError("Telegram API request failed: {0}".format(err)) from err

        elapsed = time.monotonic() - started_at
        try:
            decoded = json.loads(raw_response)
        except json.JSONDecodeError as err:
            LOGGER.error(
                "[telegram_api.TelegramBotApi._call] Telegram API returned non-JSON response",
                extra={"method": method, "elapsed_seconds": round(elapsed, 3)},
            )
            raise TelegramApiError("Telegram API returned non-JSON response") from err

        if not decoded.get("ok", False):
            LOGGER.error(
                "[telegram_api.TelegramBotApi._call] Telegram API returned an application error",
                extra={"method": method, "elapsed_seconds": round(elapsed, 3), "response": decoded},
            )
            raise TelegramApiError("Telegram API returned an error: {0}".format(decoded))

        LOGGER.info(
            "[telegram_api.TelegramBotApi._call] Telegram API call succeeded",
            extra={"method": method, "elapsed_seconds": round(elapsed, 3)},
        )
        return decoded


def _split_message_chunks(text: str, limit: int) -> List[str]:
    if len(text) <= limit:
        return [text]

    chunks: List[str] = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = limit
        chunk = remaining[:split_at].rstrip()
        if not chunk:
            chunk = remaining[:limit]
            split_at = limit
        chunks.append(chunk)
        remaining = remaining[split_at:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks
