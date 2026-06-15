from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Protocol, Tuple
from urllib.parse import urlparse

from .models import FuelSnapshot


LOGGER = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decode_csv(value: str) -> Tuple[str, ...]:
    if not value:
        return ()
    return tuple(item for item in value.split(",") if item)


@dataclass(frozen=True)
class Subscriber:
    chat_id: int
    city: str
    fuel_codes: Tuple[str, ...]
    interval_seconds: int
    is_active: bool = True
    username: str = ""
    full_name: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


@dataclass(frozen=True)
class ConversationState:
    chat_id: int
    stage: str
    draft_city: str = ""
    draft_fuels: Tuple[str, ...] = ()
    draft_interval_seconds: Optional[int] = None
    updated_at: Optional[str] = None


@dataclass(frozen=True)
class DeliveryState:
    chat_id: int
    last_snapshot: Optional[FuelSnapshot] = None
    last_sent_at: Optional[str] = None
    last_message_text: Optional[str] = None
    last_error: Optional[str] = None
    updated_at: Optional[str] = None


class SubscriberStore(Protocol):
    def list_active_subscribers(self) -> List[Subscriber]:
        ...

    def get_subscriber(self, chat_id: int) -> Optional[Subscriber]:
        ...

    def upsert_subscriber(self, subscriber: Subscriber) -> None:
        ...

    def deactivate_subscriber(self, chat_id: int) -> None:
        ...

    def get_conversation(self, chat_id: int) -> Optional[ConversationState]:
        ...

    def save_conversation(self, state: ConversationState) -> None:
        ...

    def clear_conversation(self, chat_id: int) -> None:
        ...

    def get_delivery_state(self, chat_id: int) -> DeliveryState:
        ...

    def save_delivery_state(
        self,
        chat_id: int,
        snapshot: Optional[FuelSnapshot],
        last_sent_at: Optional[str],
        last_message_text: Optional[str] = None,
        last_error: Optional[str] = None,
    ) -> None:
        ...

    def load_update_offset(self) -> Optional[int]:
        ...

    def save_update_offset(self, next_offset: int) -> None:
        ...


class SQLiteSubscriberStore:
    def __init__(self, file_path: Path) -> None:
        self.file_path = file_path
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    def list_active_subscribers(self) -> List[Subscriber]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT chat_id, city, fuel_codes, interval_seconds, is_active, username, full_name, created_at, updated_at
                FROM subscribers
                WHERE is_active = 1
                ORDER BY chat_id
                """
            ).fetchall()
        subscribers = [self._row_to_subscriber(row) for row in rows]
        LOGGER.debug(
            "[subscriber_store.list_active_subscribers] Loaded active subscribers",
            extra={"count": len(subscribers)},
        )
        return subscribers

    def get_subscriber(self, chat_id: int) -> Optional[Subscriber]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT chat_id, city, fuel_codes, interval_seconds, is_active, username, full_name, created_at, updated_at
                FROM subscribers
                WHERE chat_id = ?
                """,
                (chat_id,),
            ).fetchone()
        return self._row_to_subscriber(row) if row is not None else None

    def upsert_subscriber(self, subscriber: Subscriber) -> None:
        existing = self.get_subscriber(subscriber.chat_id)
        created_at = existing.created_at if existing is not None else _utc_now_iso()
        updated_at = _utc_now_iso()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO subscribers (
                    chat_id, city, fuel_codes, interval_seconds, is_active, username, full_name, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    city = excluded.city,
                    fuel_codes = excluded.fuel_codes,
                    interval_seconds = excluded.interval_seconds,
                    is_active = excluded.is_active,
                    username = excluded.username,
                    full_name = excluded.full_name,
                    updated_at = excluded.updated_at
                """,
                (
                    subscriber.chat_id,
                    subscriber.city,
                    ",".join(subscriber.fuel_codes),
                    subscriber.interval_seconds,
                    1 if subscriber.is_active else 0,
                    subscriber.username,
                    subscriber.full_name,
                    created_at,
                    updated_at,
                ),
            )
            connection.commit()
        LOGGER.info(
            "[subscriber_store.upsert_subscriber] Subscriber saved",
            extra={
                "chat_id": subscriber.chat_id,
                "city": subscriber.city,
                "fuel_codes": list(subscriber.fuel_codes),
                "interval_seconds": subscriber.interval_seconds,
                "is_active": subscriber.is_active,
            },
        )

    def deactivate_subscriber(self, chat_id: int) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE subscribers SET is_active = 0, updated_at = ? WHERE chat_id = ?",
                (_utc_now_iso(), chat_id),
            )
            connection.commit()
        LOGGER.info(
            "[subscriber_store.deactivate_subscriber] Subscriber deactivated",
            extra={"chat_id": chat_id},
        )

    def get_conversation(self, chat_id: int) -> Optional[ConversationState]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT chat_id, stage, draft_city, draft_fuels, draft_interval_seconds, updated_at
                FROM conversations
                WHERE chat_id = ?
                """,
                (chat_id,),
            ).fetchone()
        if row is None:
            return None
        return ConversationState(
            chat_id=int(row["chat_id"]),
            stage=str(row["stage"]),
            draft_city=str(row["draft_city"] or ""),
            draft_fuels=_decode_csv(str(row["draft_fuels"] or "")),
            draft_interval_seconds=int(row["draft_interval_seconds"]) if row["draft_interval_seconds"] is not None else None,
            updated_at=row["updated_at"],
        )

    def save_conversation(self, state: ConversationState) -> None:
        updated_at = _utc_now_iso()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO conversations (chat_id, stage, draft_city, draft_fuels, draft_interval_seconds, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    stage = excluded.stage,
                    draft_city = excluded.draft_city,
                    draft_fuels = excluded.draft_fuels,
                    draft_interval_seconds = excluded.draft_interval_seconds,
                    updated_at = excluded.updated_at
                """,
                (
                    state.chat_id,
                    state.stage,
                    state.draft_city,
                    ",".join(state.draft_fuels),
                    state.draft_interval_seconds,
                    updated_at,
                ),
            )
            connection.commit()
        LOGGER.debug(
            "[subscriber_store.save_conversation] Conversation state saved",
            extra={
                "chat_id": state.chat_id,
                "stage": state.stage,
                "draft_city": state.draft_city,
                "draft_fuels": list(state.draft_fuels),
            },
        )

    def clear_conversation(self, chat_id: int) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM conversations WHERE chat_id = ?", (chat_id,))
            connection.commit()
        LOGGER.debug(
            "[subscriber_store.clear_conversation] Conversation state cleared",
            extra={"chat_id": chat_id},
        )

    def get_delivery_state(self, chat_id: int) -> DeliveryState:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT chat_id, last_snapshot_json, last_sent_at, last_message_text, last_error, updated_at
                FROM delivery_states
                WHERE chat_id = ?
                """,
                (chat_id,),
            ).fetchone()
        if row is None:
            return DeliveryState(chat_id=chat_id)

        snapshot = None
        if row["last_snapshot_json"]:
            snapshot = FuelSnapshot.from_dict(json.loads(str(row["last_snapshot_json"])))
        return DeliveryState(
            chat_id=int(row["chat_id"]),
            last_snapshot=snapshot,
            last_sent_at=row["last_sent_at"],
            last_message_text=row["last_message_text"],
            last_error=row["last_error"],
            updated_at=row["updated_at"],
        )

    def save_delivery_state(
        self,
        chat_id: int,
        snapshot: Optional[FuelSnapshot],
        last_sent_at: Optional[str],
        last_message_text: Optional[str] = None,
        last_error: Optional[str] = None,
    ) -> None:
        updated_at = _utc_now_iso()
        snapshot_json = json.dumps(snapshot.to_dict(), ensure_ascii=False) if snapshot is not None else None
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO delivery_states (
                    chat_id, last_snapshot_json, last_sent_at, last_message_text, last_error, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    last_snapshot_json = excluded.last_snapshot_json,
                    last_sent_at = excluded.last_sent_at,
                    last_message_text = excluded.last_message_text,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (chat_id, snapshot_json, last_sent_at, last_message_text, last_error, updated_at),
            )
            connection.commit()
        LOGGER.debug(
            "[subscriber_store.save_delivery_state] Delivery state saved",
            extra={
                "chat_id": chat_id,
                "has_snapshot": snapshot is not None,
                "last_sent_at": last_sent_at,
                "has_last_message_text": last_message_text is not None,
            },
        )

    def load_update_offset(self) -> Optional[int]:
        with self._connect() as connection:
            row = connection.execute("SELECT value FROM metadata WHERE key = 'telegram_update_offset'").fetchone()
        if row is None or row["value"] is None:
            return None
        return int(row["value"])

    def save_update_offset(self, next_offset: int) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO metadata (key, value)
                VALUES ('telegram_update_offset', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(next_offset),),
            )
            connection.commit()
        LOGGER.debug(
            "[subscriber_store.save_update_offset] Telegram update offset saved",
            extra={"next_offset": next_offset},
        )

    def _ensure_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS subscribers (
                    chat_id INTEGER PRIMARY KEY,
                    city TEXT NOT NULL,
                    fuel_codes TEXT NOT NULL,
                    interval_seconds INTEGER NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    username TEXT NOT NULL DEFAULT '',
                    full_name TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    chat_id INTEGER PRIMARY KEY,
                    stage TEXT NOT NULL,
                    draft_city TEXT NOT NULL DEFAULT '',
                    draft_fuels TEXT NOT NULL DEFAULT '',
                    draft_interval_seconds INTEGER,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS delivery_states (
                    chat_id INTEGER PRIMARY KEY,
                    last_snapshot_json TEXT,
                    last_sent_at TEXT,
                    last_message_text TEXT,
                    last_error TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )
            delivery_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(delivery_states)").fetchall()
            }
            if "last_message_text" not in delivery_columns:
                connection.execute("ALTER TABLE delivery_states ADD COLUMN last_message_text TEXT")
            connection.commit()
        LOGGER.debug(
            "[subscriber_store._ensure_schema] Subscriber store schema ensured",
            extra={"path": str(self.file_path)},
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.file_path))
        connection.row_factory = sqlite3.Row
        return connection

    def _row_to_subscriber(self, row: sqlite3.Row) -> Subscriber:
        return Subscriber(
            chat_id=int(row["chat_id"]),
            city=str(row["city"]),
            fuel_codes=_decode_csv(str(row["fuel_codes"] or "")),
            interval_seconds=int(row["interval_seconds"]),
            is_active=bool(row["is_active"]),
            username=str(row["username"] or ""),
            full_name=str(row["full_name"] or ""),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


def create_subscriber_store(database_url: str) -> SubscriberStore:
    parsed = urlparse(database_url)
    if parsed.scheme == "sqlite":
        return SQLiteSubscriberStore(Path(parsed.path))
    if parsed.scheme == "mysql":
        raise NotImplementedError(
            "MySQL backend is not implemented yet, but the repository boundary is already separated. Add a MySQLSubscriberStore with the same interface and switch TOPLIVO_DATABASE_URL."
        )
    raise ValueError("Unsupported database scheme: {0}".format(parsed.scheme or "<empty>"))
