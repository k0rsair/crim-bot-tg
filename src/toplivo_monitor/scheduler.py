from __future__ import annotations

import json
import logging
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

from .bot import BotPollResult, TelegramSubscriptionBot
from .browser import BrowserSessionManager
from .city_directory import CityDirectory
from .city_resolver import GeoJsonCityResolver
from .client import HttpFallbackClient, ToplivoClient
from .config import RuntimeSettings
from .diff import compute_snapshot_diff
from .message_builder import (
    build_change_report_message,
    build_failure_notice_message,
    build_heartbeat_message,
    build_initial_snapshot_message,
    build_recovery_notice_message,
)
from .models import FuelSnapshot, FuelStatus, StationRecord
from .parser import FuelAvailabilityParser, normalize_key
from .state import MonitorStateStore
from .subscriber_store import DeliveryState, Subscriber, SubscriberStore, create_subscriber_store
from .session_state import SessionStateStore
from .telegram_api import TelegramBotApi


LOGGER = logging.getLogger(__name__)


@dataclass
class CycleResult:
    snapshot_hash: Optional[str]
    notifications_sent: int
    processed_subscribers: int


class SubscriberMonitorRunner:
    def __init__(
        self,
        settings: RuntimeSettings,
        client: ToplivoClient,
        parser: FuelAvailabilityParser,
        state_store: MonitorStateStore,
        subscriber_store: SubscriberStore,
        bot: TelegramSubscriptionBot,
        telegram_api: TelegramBotApi,
        city_directory: CityDirectory,
    ) -> None:
        self.settings = settings
        self.client = client
        self.parser = parser
        self.state_store = state_store
        self.subscriber_store = subscriber_store
        self.bot = bot
        self.telegram_api = telegram_api
        self.city_directory = city_directory

    def process_bot_updates(self, timeout_seconds: int) -> BotPollResult:
        return self.bot.poll_updates(timeout_seconds=timeout_seconds)

    def run_cycle(self, force_delivery: bool = False) -> CycleResult:
        started_at = time.monotonic()
        active_subscribers = self.subscriber_store.list_active_subscribers()
        LOGGER.info(
            "[scheduler.SubscriberMonitorRunner.run_cycle] Monitor cycle starting",
            extra={"active_subscribers": len(active_subscribers), "force_delivery": force_delivery},
        )
        state = self.state_store.load()
        if not active_subscribers:
            LOGGER.info(
                "[scheduler.SubscriberMonitorRunner.run_cycle] No active subscribers; skipping catalog fetch",
            )
            return CycleResult(snapshot_hash=None, notifications_sent=0, processed_subscribers=0)

        try:
            html = self.client.fetch_catalog_html()
            stations = self.parser.parse_station_records(html)
            catalog_snapshot = self._build_catalog_snapshot(html, stations)
            sent_count = 0

            if state.consecutive_failures > 0:
                sent_count += self._fan_out_notice(
                    build_recovery_notice_message(catalog_snapshot, state.consecutive_failures),
                    active_subscribers,
                    message_type="recovery",
                )

            sent_count += self._dispatch_snapshot_to_subscribers(
                catalog_snapshot=catalog_snapshot,
                subscribers=active_subscribers,
                force_delivery=force_delivery,
            )

            self.state_store.record_success(catalog_snapshot)
            elapsed = time.monotonic() - started_at
            LOGGER.info(
                "[scheduler.SubscriberMonitorRunner.run_cycle] Monitor cycle completed",
                extra={
                    "snapshot_hash": catalog_snapshot.raw_hash,
                    "processed_subscribers": len(active_subscribers),
                    "notifications_sent": sent_count,
                    "elapsed_seconds": round(elapsed, 3),
                },
            )
            return CycleResult(
                snapshot_hash=catalog_snapshot.raw_hash,
                notifications_sent=sent_count,
                processed_subscribers=len(active_subscribers),
            )
        except Exception as error:
            updated_state = self.state_store.record_failure(state, str(error))
            LOGGER.error(
                "[scheduler.SubscriberMonitorRunner.run_cycle] Monitor cycle failed",
                extra={"error": str(error), "consecutive_failures": updated_state.consecutive_failures},
            )
            if updated_state.consecutive_failures == 1 or updated_state.consecutive_failures % 5 == 0:
                failure_message = build_failure_notice_message(str(error), updated_state.consecutive_failures)
                self._fan_out_notice(failure_message, active_subscribers, message_type="failure")
            raise

    def _dispatch_snapshot_to_subscribers(
        self,
        catalog_snapshot: FuelSnapshot,
        subscribers: List[Subscriber],
        force_delivery: bool,
    ) -> int:
        sent_count = 0
        now = datetime.now(timezone.utc)
        for subscriber in subscribers:
            delivery_state = self.subscriber_store.get_delivery_state(subscriber.chat_id)
            if not force_delivery and not self._is_delivery_due(subscriber, delivery_state, now):
                LOGGER.debug(
                    "[scheduler.SubscriberMonitorRunner._dispatch_snapshot_to_subscribers] Subscriber is not due yet",
                    extra={"chat_id": subscriber.chat_id, "city": subscriber.city},
                )
                continue

            subscriber_snapshot = self._build_subscriber_snapshot(catalog_snapshot, subscriber)
            diff = compute_snapshot_diff(delivery_state.last_snapshot, subscriber_snapshot)

            if force_delivery:
                message = build_heartbeat_message(subscriber_snapshot)
            elif diff.is_initial:
                message = build_initial_snapshot_message(subscriber_snapshot)
            elif diff.station_changes:
                message = build_change_report_message(subscriber_snapshot, diff)
            else:
                message = build_heartbeat_message(subscriber_snapshot)

            if self._is_duplicate_message(delivery_state, message):
                LOGGER.info(
                    "[scheduler.SubscriberMonitorRunner._dispatch_snapshot_to_subscribers] Skipping duplicate message",
                    extra={"chat_id": subscriber.chat_id, "city": subscriber.city},
                )
                self.subscriber_store.save_delivery_state(
                    chat_id=subscriber.chat_id,
                    snapshot=subscriber_snapshot,
                    last_sent_at=delivery_state.last_sent_at,
                    last_message_text=delivery_state.last_message_text,
                    last_error=None,
                )
                continue

            try:
                self.telegram_api.send_message(subscriber.chat_id, message)
                self.subscriber_store.save_delivery_state(
                    chat_id=subscriber.chat_id,
                    snapshot=subscriber_snapshot,
                    last_sent_at=now.isoformat(),
                    last_message_text=message,
                    last_error=None,
                )
                sent_count += 1
            except Exception as error:
                LOGGER.error(
                    "[scheduler.SubscriberMonitorRunner._dispatch_snapshot_to_subscribers] Failed to send subscriber notification",
                    extra={"chat_id": subscriber.chat_id, "error": str(error)},
                )
                self.subscriber_store.save_delivery_state(
                    chat_id=subscriber.chat_id,
                    snapshot=delivery_state.last_snapshot,
                    last_sent_at=delivery_state.last_sent_at,
                    last_message_text=delivery_state.last_message_text,
                    last_error=str(error),
                )
        return sent_count

    def _fan_out_notice(self, message: str, subscribers: List[Subscriber], message_type: str) -> int:
        sent_count = 0
        for subscriber in subscribers:
            try:
                self.telegram_api.send_message(subscriber.chat_id, message)
                sent_count += 1
            except Exception as error:
                LOGGER.warning(
                    "[scheduler.SubscriberMonitorRunner._fan_out_notice] Failed to send notice",
                    extra={"chat_id": subscriber.chat_id, "message_type": message_type, "error": str(error)},
                )
        return sent_count

    def _build_catalog_snapshot(self, html: str, stations: List[StationRecord]) -> FuelSnapshot:
        return FuelSnapshot.create(
            source_url=self.settings.base_url,
            target_city="__catalog__",
            fetched_at=datetime.now(timezone.utc).isoformat(),
            filters={
                "category": list(self.settings.monitored_categories),
                "payment": list(self.settings.payment_methods),
                "city_directory": list(self.city_directory.list_cities()),
            },
            stations=sorted(stations, key=lambda station: (station.city, station.name, station.address)),
            raw_html=html,
        )

    def _build_subscriber_snapshot(self, catalog_snapshot: FuelSnapshot, subscriber: Subscriber) -> FuelSnapshot:
        selected_stations: List[StationRecord] = []
        target_city_key = normalize_key(subscriber.city)
        for station in catalog_snapshot.stations:
            if normalize_key(station.city) != target_city_key:
                continue
            filtered_fuels = {
                fuel_code: observation
                for fuel_code, observation in station.fuels.items()
                if fuel_code in subscriber.fuel_codes
            }
            if not any(observation.status == FuelStatus.AVAILABLE for observation in filtered_fuels.values()):
                continue
            selected_stations.append(
                StationRecord(
                    name=station.name,
                    address=station.address,
                    city=station.city,
                    latitude=station.latitude,
                    longitude=station.longitude,
                    fuels=filtered_fuels,
                )
            )

        snapshot_seed = json.dumps(
            {
                "city": subscriber.city,
                "fuel_codes": list(subscriber.fuel_codes),
                "stations": [station.to_dict() for station in selected_stations],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return FuelSnapshot.create(
            source_url=catalog_snapshot.source_url,
            target_city=subscriber.city,
            fetched_at=catalog_snapshot.fetched_at,
            filters={
                "category": list(subscriber.fuel_codes),
                "payment": list(self.settings.payment_methods),
            },
            stations=selected_stations,
            raw_html=snapshot_seed,
        )

    def _is_delivery_due(self, subscriber: Subscriber, delivery_state: DeliveryState, now: datetime) -> bool:
        if delivery_state.last_sent_at is None:
            return True
        last_sent_at = datetime.fromisoformat(delivery_state.last_sent_at)
        return (now - last_sent_at).total_seconds() >= self.settings.default_subscription_interval_seconds

    def _is_duplicate_message(self, delivery_state: DeliveryState, message: str) -> bool:
        return delivery_state.last_message_text == message


def build_monitor_runner(settings: RuntimeSettings) -> SubscriberMonitorRunner:
    if settings.geojson_path is None:
        raise RuntimeError("TOPLIVO_GEOJSON_PATH is required for city-based subscriber mode")

    session_state_store = SessionStateStore(settings.session_state_file)
    browser_session = BrowserSessionManager(settings=settings, state_store=session_state_store)
    fallback_client = HttpFallbackClient(settings=settings, state_store=session_state_store)
    client = ToplivoClient(settings=settings, browser_session=browser_session, fallback_client=fallback_client)
    city_resolver = GeoJsonCityResolver.from_file(
        file_path=settings.geojson_path,
        property_names=settings.geojson_city_property_names,
    )
    city_directory = CityDirectory.from_resolver(city_resolver)
    parser = FuelAvailabilityParser(
        monitored_fuels=settings.monitored_categories,
        target_city=settings.target_city,
        station_hints=settings.station_hints,
        city_resolver=city_resolver,
    )
    state_store = MonitorStateStore(settings.state_file)
    subscriber_store = create_subscriber_store(settings.database_url)
    telegram_api = TelegramBotApi(settings)
    bot = TelegramSubscriptionBot(
        settings=settings,
        api=telegram_api,
        subscriber_store=subscriber_store,
        city_directory=city_directory,
    )
    return SubscriberMonitorRunner(
        settings=settings,
        client=client,
        parser=parser,
        state_store=state_store,
        subscriber_store=subscriber_store,
        bot=bot,
        telegram_api=telegram_api,
        city_directory=city_directory,
    )


def run_check_now(settings: RuntimeSettings) -> int:
    runner = build_monitor_runner(settings)
    runner.run_cycle(force_delivery=True)
    return 0


def run_city_summary(settings: RuntimeSettings) -> int:
    runner = build_monitor_runner(settings)
    html = runner.client.fetch_catalog_html()
    stations = runner.parser.parse_station_records(html)
    city_counts = Counter(station.city or "Не определено" for station in stations)
    payload = {
        "total_stations": len(stations),
        "unique_cities": len(city_counts),
        "cities": [
            {"city": city, "station_count": station_count}
            for city, station_count in sorted(city_counts.items(), key=lambda item: (-item[1], item[0]))
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    LOGGER.info(
        "[scheduler.run_city_summary] City summary generated",
        extra={"total_stations": len(stations), "unique_cities": len(city_counts)},
    )
    return 0


def run_monitor_loop(settings: RuntimeSettings) -> int:
    runner = build_monitor_runner(settings)
    next_monitor_at = time.monotonic()
    LOGGER.info(
        "[scheduler.run_monitor_loop] Starting monitor loop",
        extra={"poll_interval_seconds": settings.poll_interval_seconds},
    )
    while True:
        seconds_until_monitor = max(int(next_monitor_at - time.monotonic()), 0)
        bot_timeout = min(settings.telegram_update_timeout_seconds, seconds_until_monitor)
        try:
            bot_result = runner.process_bot_updates(timeout_seconds=bot_timeout)
            if bot_result.new_subscriptions > 0:
                next_monitor_at = time.monotonic()
        except Exception as error:
            LOGGER.error(
                "[scheduler.run_monitor_loop] Bot update polling failed",
                extra={"error": str(error)},
            )
            time.sleep(max(settings.telegram_update_timeout_seconds, 5))
            continue

        if time.monotonic() < next_monitor_at:
            continue

        tick_started_at = time.monotonic()
        try:
            runner.run_cycle(force_delivery=False)
        except Exception as error:
            LOGGER.error(
                "[scheduler.run_monitor_loop] Monitor iteration failed",
                extra={"error": str(error)},
            )
        elapsed = time.monotonic() - tick_started_at
        next_monitor_at = time.monotonic() + settings.poll_interval_seconds
        LOGGER.info(
            "[scheduler.run_monitor_loop] Loop iteration finished",
            extra={"elapsed_seconds": round(elapsed, 3), "next_cycle_in_seconds": settings.poll_interval_seconds},
        )
