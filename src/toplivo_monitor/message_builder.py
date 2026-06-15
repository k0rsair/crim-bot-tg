from __future__ import annotations

from typing import List

from .diff import SnapshotDiff, StationChange
from .models import FuelSnapshot, FuelStatus


FUEL_LABELS = {
    "ai92": "АИ-92",
    "ai92p": "АИ-92+",
    "ai95": "АИ-95",
    "ai95p": "АИ-95+",
    "ai100": "100",
}

STATUS_LABELS = {
    FuelStatus.AVAILABLE: "есть",
    FuelStatus.UNAVAILABLE: "нет",
    FuelStatus.UNKNOWN: "неизвестно",
    None: "неизвестно",
}


def build_initial_snapshot_message(snapshot: FuelSnapshot) -> str:
    lines = [
        "Подписка на топливо: стартовый снимок",
        "Город: {0}".format(_build_scope_label(snapshot)),
        "Топливо: {0}".format(_build_fuel_scope_label(snapshot)),
        "АЗС в выборке: {0}".format(len(snapshot.stations)),
        "",
    ]
    lines.extend(_render_station_snapshot_lines(snapshot))
    return "\n".join(lines).strip()


def build_change_report_message(snapshot: FuelSnapshot, diff: SnapshotDiff) -> str:
    lines = [
        "Подписка на топливо: появилось топливо",
        "Город: {0}".format(_build_scope_label(snapshot)),
        "Топливо: {0}".format(_build_fuel_scope_label(snapshot)),
        "АЗС с новым наличием: {0}".format(len(diff.station_changes)),
        "",
    ]
    for station_change in diff.station_changes:
        lines.extend(_render_station_change(station_change))
    return "\n".join(lines).strip()


def build_heartbeat_message(snapshot: FuelSnapshot) -> str:
    lines = [
        "Подписка на топливо: текущий статус",
        "Город: {0}".format(_build_scope_label(snapshot)),
        "Топливо: {0}".format(_build_fuel_scope_label(snapshot)),
        "АЗС в выборке: {0}".format(len(snapshot.stations)),
        "",
    ]
    lines.extend(_render_station_snapshot_lines(snapshot))
    return "\n".join(lines).strip()


def build_failure_notice_message(error_message: str, consecutive_failures: int) -> str:
    return "\n".join(
        [
            "Подписка на топливо: ошибка",
            "Подряд неудачных попыток: {0}".format(consecutive_failures),
            "Причина: {0}".format(error_message),
        ]
    )


def build_recovery_notice_message(snapshot: FuelSnapshot, recovered_after_failures: int) -> str:
    return "\n".join(
        [
            "Подписка на топливо: восстановление",
            "После ошибок подряд: {0}".format(recovered_after_failures),
            "Город: {0}".format(_build_scope_label(snapshot)),
            "Топливо: {0}".format(_build_fuel_scope_label(snapshot)),
            "АЗС в выборке: {0}".format(len(snapshot.stations)),
        ]
    )


def _build_scope_label(snapshot: FuelSnapshot) -> str:
    hints = snapshot.filters.get("station_hints", [])
    if hints:
        return ", ".join(hints)
    return snapshot.target_city


def _build_fuel_scope_label(snapshot: FuelSnapshot) -> str:
    categories = snapshot.filters.get("category", [])
    if not categories:
        return "все категории"
    return ", ".join(FUEL_LABELS.get(category, category) for category in categories)


def _render_station_snapshot_lines(snapshot: FuelSnapshot) -> List[str]:
    if not snapshot.stations:
        return ["• Сейчас по выбранным фильтрам доступных АЗС нет"]

    rendered = []
    for station in snapshot.stations:
        available_fuels = _render_available_fuel_labels(sorted(station.fuels.items()))
        station_line = "• {0}: {1}".format(station.name, ", ".join(available_fuels))
        map_link = _build_yandex_maps_link(station.latitude, station.longitude)
        if map_link:
            station_line = "{0}\n  Яндекс Карты: {1}".format(station_line, map_link)
        rendered.append(station_line)
    return rendered


def _render_station_change(station_change: StationChange) -> List[str]:
    appeared_fuels = ", ".join(
        FUEL_LABELS.get(fuel_change.fuel_code, fuel_change.fuel_code)
        for fuel_change in station_change.fuel_changes
    )
    available_fuels = ", ".join(
        FUEL_LABELS.get(fuel_code, fuel_code) for fuel_code in station_change.available_fuel_codes
    )
    lines = [
        "• {0}".format(station_change.station_name),
        "  Появилось: {0}".format(appeared_fuels),
        "  Сейчас доступно: {0}".format(available_fuels or "нет данных"),
    ]
    map_link = _build_yandex_maps_link(station_change.latitude, station_change.longitude)
    if map_link:
        lines.append("  Яндекс Карты: {0}".format(map_link))
    return lines


def _render_available_fuel_labels(fuel_items) -> List[str]:
    return [
        FUEL_LABELS.get(fuel_code, fuel_code)
        for fuel_code, observation in fuel_items
        if observation.status == FuelStatus.AVAILABLE
    ]


def _build_yandex_maps_link(latitude, longitude) -> str:
    if latitude is None or longitude is None:
        return ""
    return "https://yandex.ru/maps/?pt={0},{1}&z=16".format(longitude, latitude)
