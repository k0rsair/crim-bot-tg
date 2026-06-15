from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


LOGGER = logging.getLogger(__name__)


@dataclass
class SessionState:
    cookies: List[Dict[str, Any]] = field(default_factory=list)
    user_agent: Optional[str] = None
    last_barrier_passed_at: Optional[str] = None
    last_success_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cookies": self.cookies,
            "user_agent": self.user_agent,
            "last_barrier_passed_at": self.last_barrier_passed_at,
            "last_success_at": self.last_success_at,
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "SessionState":
        return cls(
            cookies=list(payload.get("cookies", [])),
            user_agent=payload.get("user_agent"),
            last_barrier_passed_at=payload.get("last_barrier_passed_at"),
            last_success_at=payload.get("last_success_at"),
        )

    def cookie_header(self) -> str:
        pairs = []
        for cookie in self.cookies:
            name = cookie.get("name")
            value = cookie.get("value")
            if not name or value is None:
                continue
            pairs.append("{0}={1}".format(name, value))
        return "; ".join(pairs)


class SessionStateStore:
    def __init__(self, file_path: Path) -> None:
        self.file_path = file_path

    def load(self) -> SessionState:
        LOGGER.debug(
            "[session_state.load] Loading session state",
            extra={"path": str(self.file_path)},
        )
        if not self.file_path.exists():
            LOGGER.warning(
                "[session_state.load] Session state file is missing",
                extra={"path": str(self.file_path)},
            )
            return SessionState()

        try:
            payload = json.loads(self.file_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            LOGGER.error(
                "[session_state.load] Session state is invalid JSON",
                extra={"path": str(self.file_path), "error": str(error)},
            )
            return SessionState()

        LOGGER.info(
            "[session_state.load] Session state restored",
            extra={
                "path": str(self.file_path),
                "cookie_count": len(payload.get("cookies", [])),
            },
        )
        return SessionState.from_dict(payload)

    def save(self, state: SessionState) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        LOGGER.debug(
            "[session_state.save] Persisting session state",
            extra={
                "path": str(self.file_path),
                "cookie_count": len(state.cookies),
            },
        )
        self.file_path.write_text(
            json.dumps(state.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        LOGGER.info(
            "[session_state.save] Session state saved",
            extra={
                "path": str(self.file_path),
                "saved_at": datetime.now(timezone.utc).isoformat(),
            },
        )
