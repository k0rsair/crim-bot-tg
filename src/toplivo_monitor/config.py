from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple
from urllib.parse import urlparse


LOGGER = logging.getLogger(__name__)


class ConfigError(ValueError):
    """Raised when runtime configuration is invalid."""


def _parse_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.exists():
        LOGGER.debug(
            "[config._parse_env_file] Env file is missing",
            extra={"path": str(path)},
        )
        return values

    LOGGER.debug(
        "[config._parse_env_file] Loading env file",
        extra={"path": str(path)},
    )
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            LOGGER.warning(
                "[config._parse_env_file] Ignoring malformed env line",
                extra={"path": str(path), "line_number": line_number},
            )
            continue
        key, raw_value = stripped.split("=", 1)
        values[key.strip()] = raw_value.strip().strip("\"").strip("'")
    LOGGER.debug(
        "[config._parse_env_file] Env file loaded",
        extra={"path": str(path), "keys": sorted(values)},
    )
    return values


def _parse_csv(raw_value: str, field_name: str) -> Tuple[str, ...]:
    values = tuple(item.strip() for item in raw_value.split(",") if item.strip())
    if not values:
        raise ConfigError("Empty CSV value for {0}".format(field_name))
    return values


def _parse_int(raw_value: str, field_name: str, minimum: int = 1) -> int:
    try:
        parsed = int(raw_value)
    except ValueError as error:
        raise ConfigError("Expected integer for {0}".format(field_name)) from error
    if parsed < minimum:
        raise ConfigError("{0} must be >= {1}".format(field_name, minimum))
    return parsed


def _parse_int_csv(raw_value: str, field_name: str, minimum: int = 1) -> Tuple[int, ...]:
    values = []
    for chunk in raw_value.split(","):
        stripped = chunk.strip()
        if not stripped:
            continue
        values.append(_parse_int(stripped, field_name, minimum=minimum))
    if not values:
        raise ConfigError("Empty CSV value for {0}".format(field_name))
    return tuple(values)


def _parse_bool(raw_value: str, field_name: str) -> bool:
    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigError("Expected boolean for {0}".format(field_name))


@dataclass(frozen=True)
class RuntimeSettings:
    base_url: str
    target_city: str
    station_hints: Tuple[str, ...]
    monitored_categories: Tuple[str, ...]
    payment_methods: Tuple[str, ...]
    poll_interval_seconds: int
    request_timeout_seconds: int
    navigation_timeout_seconds: int
    barrier_wait_seconds: int
    max_barrier_attempts: int
    max_network_retries: int
    telegram_bot_token: str
    telegram_chat_id: str
    telegram_update_timeout_seconds: int
    subscription_db_file: Path
    database_url: str
    default_subscription_interval_seconds: int
    allowed_subscription_intervals_seconds: Tuple[int, ...]
    state_dir: Path
    state_file: Path
    browser_profile_dir: Path
    session_state_file: Path
    geojson_path: Optional[Path]
    geojson_city_property_names: Tuple[str, ...]
    log_level: str
    dry_run: bool

    def validate(self) -> None:
        parsed_url = urlparse(self.base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ConfigError("TOPLIVO_BASE_URL must be an absolute HTTP(S) URL")
        if not self.target_city.strip():
            raise ConfigError("TOPLIVO_TARGET_CITY is required")
        if not self.telegram_bot_token:
            raise ConfigError("TELEGRAM_BOT_TOKEN is required")
        if self.geojson_path is not None and not self.geojson_path.exists():
            raise ConfigError("TOPLIVO_GEOJSON_PATH does not exist")
        if not self.geojson_city_property_names:
            raise ConfigError("TOPLIVO_GEOJSON_CITY_PROPERTIES must not be empty")
        if self.default_subscription_interval_seconds not in self.allowed_subscription_intervals_seconds:
            raise ConfigError("TOPLIVO_DEFAULT_SUBSCRIPTION_INTERVAL_SECONDS must be included in TOPLIVO_ALLOWED_INTERVALS_SECONDS")
        if self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError("TOPLIVO_LOG_LEVEL is invalid")

    def ensure_runtime_directories(self) -> None:
        LOGGER.debug(
            "[config.ensure_runtime_directories] Ensuring runtime directories",
            extra={
                "state_dir": str(self.state_dir),
                "browser_profile_dir": str(self.browser_profile_dir),
            },
        )
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.browser_profile_dir.mkdir(parents=True, exist_ok=True)

    def redacted_dict(self) -> Dict[str, object]:
        return {
            "base_url": self.base_url,
            "target_city": self.target_city,
            "station_hints": list(self.station_hints),
            "monitored_categories": list(self.monitored_categories),
            "payment_methods": list(self.payment_methods),
            "poll_interval_seconds": self.poll_interval_seconds,
            "request_timeout_seconds": self.request_timeout_seconds,
            "navigation_timeout_seconds": self.navigation_timeout_seconds,
            "barrier_wait_seconds": self.barrier_wait_seconds,
            "max_barrier_attempts": self.max_barrier_attempts,
            "max_network_retries": self.max_network_retries,
            "telegram_bot_token": _redact_secret(self.telegram_bot_token),
            "telegram_chat_id": self.telegram_chat_id,
            "telegram_update_timeout_seconds": self.telegram_update_timeout_seconds,
            "subscription_db_file": str(self.subscription_db_file),
            "database_url": self.database_url,
            "default_subscription_interval_seconds": self.default_subscription_interval_seconds,
            "allowed_subscription_intervals_seconds": list(self.allowed_subscription_intervals_seconds),
            "state_dir": str(self.state_dir),
            "state_file": str(self.state_file),
            "browser_profile_dir": str(self.browser_profile_dir),
            "session_state_file": str(self.session_state_file),
            "geojson_path": str(self.geojson_path) if self.geojson_path else None,
            "geojson_city_property_names": list(self.geojson_city_property_names),
            "log_level": self.log_level,
            "dry_run": self.dry_run,
        }

    def should_use_full_catalog_fetch(self) -> bool:
        return bool(self.station_hints or self.geojson_path)


def _redact_secret(secret: str) -> str:
    if len(secret) <= 6:
        return "***"
    return "{0}***{1}".format(secret[:3], secret[-3:])


def load_runtime_settings(
    environ: Optional[Mapping[str, str]] = None,
    env_file: Optional[Path] = None,
    project_root: Optional[Path] = None,
) -> RuntimeSettings:
    root = (project_root or Path.cwd()).resolve()
    env_path = env_file or (root / ".env")
    env_values = _parse_env_file(env_path)
    merged: Dict[str, str] = dict(env_values)
    source_environment = dict(os.environ if environ is None else environ)
    merged.update(source_environment)

    LOGGER.debug(
        "[config.load_runtime_settings] Loaded config sources",
        extra={
            "project_root": str(root),
            "env_file": str(env_path),
            "env_file_keys": sorted(env_values),
            "environment_keys_count": len(source_environment),
        },
    )

    state_dir = (root / merged.get("TOPLIVO_STATE_DIR", ".state")).resolve()
    browser_profile_dir = (root / merged.get("TOPLIVO_BROWSER_PROFILE_DIR", "playwright-profile")).resolve()
    subscription_db_file = (state_dir / merged.get("TOPLIVO_SUBSCRIPTION_DB_FILE", "subscribers.sqlite3")).resolve()
    database_url = merged.get("TOPLIVO_DATABASE_URL", "").strip() or "sqlite:///{0}".format(subscription_db_file.as_posix())
    raw_geojson_path = merged.get("TOPLIVO_GEOJSON_PATH", "").strip()
    geojson_path = (root / raw_geojson_path).resolve() if raw_geojson_path else None
    allowed_subscription_intervals_seconds = _parse_int_csv(
        merged.get("TOPLIVO_ALLOWED_INTERVALS_SECONDS", "300,900,1800,3600"),
        "TOPLIVO_ALLOWED_INTERVALS_SECONDS",
    )

    settings = RuntimeSettings(
        base_url=merged.get("TOPLIVO_BASE_URL", "https://toplivo.rk.gov.ru/"),
        target_city=merged.get("TOPLIVO_TARGET_CITY", "Евпатория").strip(),
        station_hints=tuple(
            item.strip()
            for item in merged.get("TOPLIVO_STATION_HINTS", "").split(",")
            if item.strip()
        ),
        monitored_categories=_parse_csv(
            merged.get("TOPLIVO_CATEGORIES", "ai92,ai92p,ai95,ai95p,ai100"),
            "TOPLIVO_CATEGORIES",
        ),
        payment_methods=_parse_csv(
            merged.get("TOPLIVO_PAYMENT_METHODS", "money"),
            "TOPLIVO_PAYMENT_METHODS",
        ),
        poll_interval_seconds=_parse_int(
            merged.get("TOPLIVO_POLL_INTERVAL_SECONDS", "300"),
            "TOPLIVO_POLL_INTERVAL_SECONDS",
        ),
        request_timeout_seconds=_parse_int(
            merged.get("TOPLIVO_REQUEST_TIMEOUT_SECONDS", "45"),
            "TOPLIVO_REQUEST_TIMEOUT_SECONDS",
        ),
        navigation_timeout_seconds=_parse_int(
            merged.get("TOPLIVO_NAVIGATION_TIMEOUT_SECONDS", "90"),
            "TOPLIVO_NAVIGATION_TIMEOUT_SECONDS",
        ),
        barrier_wait_seconds=_parse_int(
            merged.get("TOPLIVO_BARRIER_WAIT_SECONDS", "6"),
            "TOPLIVO_BARRIER_WAIT_SECONDS",
        ),
        max_barrier_attempts=_parse_int(
            merged.get("TOPLIVO_MAX_BARRIER_ATTEMPTS", "3"),
            "TOPLIVO_MAX_BARRIER_ATTEMPTS",
        ),
        max_network_retries=_parse_int(
            merged.get("TOPLIVO_MAX_NETWORK_RETRIES", "2"),
            "TOPLIVO_MAX_NETWORK_RETRIES",
        ),
        telegram_bot_token=merged.get("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=merged.get("TELEGRAM_CHAT_ID", ""),
        telegram_update_timeout_seconds=_parse_int(
            merged.get("TOPLIVO_TELEGRAM_UPDATE_TIMEOUT_SECONDS", "10"),
            "TOPLIVO_TELEGRAM_UPDATE_TIMEOUT_SECONDS",
        ),
        subscription_db_file=subscription_db_file,
        database_url=database_url,
        default_subscription_interval_seconds=_parse_int(
            merged.get("TOPLIVO_DEFAULT_SUBSCRIPTION_INTERVAL_SECONDS", "300"),
            "TOPLIVO_DEFAULT_SUBSCRIPTION_INTERVAL_SECONDS",
        ),
        allowed_subscription_intervals_seconds=allowed_subscription_intervals_seconds,
        state_dir=state_dir,
        state_file=state_dir / "last_snapshot.json",
        browser_profile_dir=browser_profile_dir,
        session_state_file=state_dir / "session_state.json",
        geojson_path=geojson_path,
        geojson_city_property_names=tuple(
            item.strip()
            for item in merged.get(
                "TOPLIVO_GEOJSON_CITY_PROPERTIES",
                "name,NAME,city,CITY,title,Title",
            ).split(",")
            if item.strip()
        ),
        log_level=merged.get("TOPLIVO_LOG_LEVEL", "DEBUG").upper(),
        dry_run=_parse_bool(merged.get("TOPLIVO_DRY_RUN", "false"), "TOPLIVO_DRY_RUN"),
    )
    settings.validate()
    LOGGER.info(
        "[config.load_runtime_settings] Effective configuration loaded",
        extra={"settings": settings.redacted_dict()},
    )
    return settings
