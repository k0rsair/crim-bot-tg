from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .models import FuelSnapshot


LOGGER = logging.getLogger(__name__)


@dataclass
class MonitorState:
    last_snapshot: Optional[FuelSnapshot] = None
    consecutive_failures: int = 0
    last_error: Optional[str] = None
    last_failure_at: Optional[str] = None
    last_success_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "last_snapshot": self.last_snapshot.to_dict() if self.last_snapshot else None,
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error,
            "last_failure_at": self.last_failure_at,
            "last_success_at": self.last_success_at,
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "MonitorState":
        raw_snapshot = payload.get("last_snapshot")
        snapshot = FuelSnapshot.from_dict(raw_snapshot) if raw_snapshot else None
        return cls(
            last_snapshot=snapshot,
            consecutive_failures=int(payload.get("consecutive_failures", 0)),
            last_error=payload.get("last_error"),
            last_failure_at=payload.get("last_failure_at"),
            last_success_at=payload.get("last_success_at"),
        )


class MonitorStateStore:
    def __init__(self, file_path: Path) -> None:
        self.file_path = file_path

    def load(self) -> MonitorState:
        LOGGER.debug(
            "[state.MonitorStateStore.load] Loading monitor state",
            extra={"path": str(self.file_path)},
        )
        if not self.file_path.exists():
            LOGGER.warning(
                "[state.MonitorStateStore.load] State file is missing; returning default state",
                extra={"path": str(self.file_path)},
            )
            return MonitorState()

        try:
            payload = json.loads(self.file_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            LOGGER.warning(
                "[state.MonitorStateStore.load] State file is corrupted; starting fresh",
                extra={"path": str(self.file_path), "error": str(error)},
            )
            return MonitorState()

        state = MonitorState.from_dict(payload)
        LOGGER.info(
            "[state.MonitorStateStore.load] Monitor state loaded",
            extra={
                "path": str(self.file_path),
                "has_snapshot": state.last_snapshot is not None,
                "consecutive_failures": state.consecutive_failures,
            },
        )
        return state

    def save(self, state: MonitorState) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        LOGGER.debug(
            "[state.MonitorStateStore.save] Saving monitor state",
            extra={
                "path": str(self.file_path),
                "has_snapshot": state.last_snapshot is not None,
                "consecutive_failures": state.consecutive_failures,
            },
        )
        self.file_path.write_text(
            json.dumps(state.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        LOGGER.info(
            "[state.MonitorStateStore.save] Monitor state saved",
            extra={"path": str(self.file_path)},
        )

    def record_success(self, snapshot: FuelSnapshot) -> MonitorState:
        state = MonitorState(
            last_snapshot=snapshot,
            consecutive_failures=0,
            last_error=None,
            last_failure_at=None,
            last_success_at=datetime.now(timezone.utc).isoformat(),
        )
        self.save(state)
        return state

    def record_failure(self, existing_state: MonitorState, error_message: str) -> MonitorState:
        state = MonitorState(
            last_snapshot=existing_state.last_snapshot,
            consecutive_failures=existing_state.consecutive_failures + 1,
            last_error=error_message,
            last_failure_at=datetime.now(timezone.utc).isoformat(),
            last_success_at=existing_state.last_success_at,
        )
        self.save(state)
        return state
