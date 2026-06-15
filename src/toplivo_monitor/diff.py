from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from .models import FuelSnapshot, FuelStatus, StationRecord


LOGGER = logging.getLogger(__name__)


@dataclass
class FuelStatusChange:
    fuel_code: str
    previous_status: Optional[FuelStatus]
    current_status: Optional[FuelStatus]


@dataclass
class StationChange:
    station_key: str
    station_name: str
    address: str
    change_type: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    available_fuel_codes: List[str] = field(default_factory=list)
    fuel_changes: List[FuelStatusChange] = field(default_factory=list)


@dataclass
class SnapshotDiff:
    is_initial: bool
    previous_hash: Optional[str]
    current_hash: str
    station_changes: List[StationChange]

    def has_changes(self) -> bool:
        return self.is_initial or bool(self.station_changes)


def compute_snapshot_diff(previous: Optional[FuelSnapshot], current: FuelSnapshot) -> SnapshotDiff:
    LOGGER.debug(
        "[diff.compute_snapshot_diff] Computing snapshot diff",
        extra={
            "previous_hash": previous.raw_hash if previous else None,
            "current_hash": current.raw_hash,
        },
    )
    if previous is None:
        initial_changes = [
            StationChange(
                station_key=station.key(),
                station_name=station.name,
                address=station.address,
                change_type="initial",
                latitude=station.latitude,
                longitude=station.longitude,
                available_fuel_codes=_collect_available_fuel_codes(station),
                fuel_changes=[
                    FuelStatusChange(
                        fuel_code=fuel_code,
                        previous_status=None,
                        current_status=observation.status,
                    )
                    for fuel_code, observation in sorted(station.fuels.items())
                ],
            )
            for station in current.stations
        ]
        LOGGER.info(
            "[diff.compute_snapshot_diff] Initial snapshot detected",
            extra={"station_count": len(initial_changes)},
        )
        return SnapshotDiff(
            is_initial=True,
            previous_hash=None,
            current_hash=current.raw_hash,
            station_changes=initial_changes,
        )

    previous_by_key = {station.key(): station for station in previous.stations}
    current_by_key = {station.key(): station for station in current.stations}

    station_changes: List[StationChange] = []
    for station_key, current_station in current_by_key.items():
        previous_station = previous_by_key.get(station_key)
        if previous_station is None:
            added_station_change = _build_added_station_change(current_station)
            if added_station_change.fuel_changes:
                station_changes.append(added_station_change)
            continue

        fuel_changes = _collect_available_fuel_changes(previous_station, current_station)
        if fuel_changes:
            station_changes.append(
                StationChange(
                    station_key=station_key,
                    station_name=current_station.name,
                    address=current_station.address,
                    change_type="fuel_appeared",
                    latitude=current_station.latitude,
                    longitude=current_station.longitude,
                    available_fuel_codes=_collect_available_fuel_codes(current_station),
                    fuel_changes=fuel_changes,
                )
            )

    LOGGER.info(
        "[diff.compute_snapshot_diff] Snapshot diff computed",
        extra={"changed_station_count": len(station_changes)},
    )
    return SnapshotDiff(
        is_initial=False,
        previous_hash=previous.raw_hash,
        current_hash=current.raw_hash,
        station_changes=station_changes,
    )


def _collect_available_fuel_changes(previous_station: StationRecord, current_station: StationRecord) -> List[FuelStatusChange]:
    changes: List[FuelStatusChange] = []
    fuel_codes = sorted(set(previous_station.fuels) | set(current_station.fuels))
    for fuel_code in fuel_codes:
        previous_observation = previous_station.fuels.get(fuel_code)
        current_observation = current_station.fuels.get(fuel_code)
        previous_status = previous_observation.status if previous_observation else None
        current_status = current_observation.status if current_observation else None
        if current_status != FuelStatus.AVAILABLE:
            continue
        if previous_status == FuelStatus.AVAILABLE:
            continue
        changes.append(
            FuelStatusChange(
                fuel_code=fuel_code,
                previous_status=previous_status,
                current_status=current_status,
            )
        )
    return changes


def _build_added_station_change(current_station: StationRecord) -> StationChange:
    available_fuel_codes = _collect_available_fuel_codes(current_station)
    return StationChange(
        station_key=current_station.key(),
        station_name=current_station.name,
        address=current_station.address,
        change_type="station_added",
        latitude=current_station.latitude,
        longitude=current_station.longitude,
        available_fuel_codes=available_fuel_codes,
        fuel_changes=[
            FuelStatusChange(
                fuel_code=fuel_code,
                previous_status=None,
                current_status=observation.status,
            )
            for fuel_code, observation in sorted(current_station.fuels.items())
            if observation.status == FuelStatus.AVAILABLE
        ],
    )


def _collect_available_fuel_codes(station: StationRecord) -> List[str]:
    return [
        fuel_code
        for fuel_code, observation in sorted(station.fuels.items())
        if observation.status == FuelStatus.AVAILABLE
    ]
