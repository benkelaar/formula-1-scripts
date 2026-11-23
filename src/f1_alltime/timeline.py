"""Frame-rate-independent animation timeline for ranking snapshots."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterator, Sequence


@dataclass(frozen=True)
class TimelineSettings:
    fps: int
    visible_drivers: int
    overscan: int = 3
    intro_seconds: float = 2.0
    transition_seconds: float = 1.0
    settle_seconds: float = 0.4
    final_hold_seconds: float = 8.0
    fade_seconds: float = 0.6

    def __post_init__(self) -> None:
        if self.fps <= 0:
            raise ValueError("fps must be positive")
        if self.visible_drivers <= 0:
            raise ValueError("visible driver count must be positive")
        if self.overscan < 0:
            raise ValueError("overscan cannot be negative")
        for name in (
            "intro_seconds",
            "transition_seconds",
            "settle_seconds",
            "final_hold_seconds",
            "fade_seconds",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.transition_seconds == 0:
            raise ValueError("transition_seconds must be positive")


@dataclass(frozen=True)
class DriverState:
    driver_id: str
    rank: float
    points: float
    opacity: float


@dataclass(frozen=True)
class FrameState:
    phase: str
    season: int
    next_season: int | None
    progress: float
    scale_max: float
    drivers: tuple[DriverState, ...]
    fade: float = 0.0


@dataclass(frozen=True)
class _Snapshot:
    season: int
    rows: dict[str, tuple[int, int]]


class Timeline:
    """Sample deterministic presentation states from cumulative snapshots."""

    def __init__(self, snapshots: Sequence[dict[str, Any]], settings: TimelineSettings):
        self.settings = settings
        self.snapshots = tuple(_parse_snapshot(value) for value in snapshots)
        if not self.snapshots:
            raise ValueError("timeline requires at least one season snapshot")
        seasons = [snapshot.season for snapshot in self.snapshots]
        if any(later <= earlier for earlier, later in zip(seasons, seasons[1:])):
            raise ValueError("timeline seasons must be strictly increasing")
        self.duration = (
            settings.intro_seconds
            + max(0, len(self.snapshots) - 1)
            * (settings.settle_seconds + settings.transition_seconds)
            + settings.final_hold_seconds
            + settings.fade_seconds
        )
        self.frame_count = max(1, round(self.duration * settings.fps))

    def frames(self) -> Iterator[FrameState]:
        for index in range(self.frame_count):
            yield self.state_at(index / self.settings.fps)

    def state_at(self, seconds: float) -> FrameState:
        if not math.isfinite(seconds):
            raise ValueError("timeline time must be finite")
        time = min(max(seconds, 0.0), self.duration)
        if time < self.settings.intro_seconds:
            return self._endpoint(self.snapshots[0], "intro")
        time -= self.settings.intro_seconds

        interval = self.settings.settle_seconds + self.settings.transition_seconds
        transition_count = len(self.snapshots) - 1
        for index in range(transition_count):
            if time < self.settings.settle_seconds:
                return self._endpoint(self.snapshots[index], "settle")
            time -= self.settings.settle_seconds
            if time <= self.settings.transition_seconds:
                linear = min(1.0, time / self.settings.transition_seconds)
                return self._transition(
                    self.snapshots[index], self.snapshots[index + 1], smootherstep(linear)
                )
            time -= self.settings.transition_seconds

        final = self.snapshots[-1]
        if time < self.settings.final_hold_seconds:
            return self._endpoint(final, "final")
        time -= self.settings.final_hold_seconds
        fade = 1.0 if self.settings.fade_seconds == 0 else min(
            1.0,
            max(0.0, (time + 1 / self.settings.fps) / self.settings.fade_seconds),
        )
        state = self._endpoint(final, "fade")
        return FrameState(**{**state.__dict__, "fade": fade})

    def _endpoint(self, snapshot: _Snapshot, phase: str) -> FrameState:
        cutoff = self.settings.visible_drivers + self.settings.overscan
        drivers = tuple(
            DriverState(driver_id, float(rank), float(points), _visibility(rank, cutoff))
            for driver_id, (rank, points) in sorted(
                snapshot.rows.items(), key=lambda item: (item[1][0], item[0])
            )
            if rank <= cutoff + 1
        )
        maximum = max((driver.points for driver in drivers), default=1.0)
        return FrameState(phase, snapshot.season, None, 1.0, _padded_scale(maximum), drivers)

    def _transition(self, first: _Snapshot, second: _Snapshot, progress: float) -> FrameState:
        cutoff = self.settings.visible_drivers + self.settings.overscan
        offscreen = float(cutoff + 1)
        driver_ids = set(first.rows) | set(second.rows)
        drivers = []
        for driver_id in driver_ids:
            first_rank, first_points = first.rows.get(driver_id, (int(offscreen), 0))
            second_rank, second_points = second.rows.get(
                driver_id, (int(offscreen), first_points)
            )
            rank = _lerp(first_rank, second_rank, progress)
            points = _lerp(first_points, second_points, progress)
            opacity = _lerp(
                _visibility(first_rank, cutoff), _visibility(second_rank, cutoff), progress
            )
            if opacity > 0 or rank <= offscreen:
                drivers.append(DriverState(driver_id, rank, points, opacity))
        drivers.sort(key=lambda row: (row.rank, row.driver_id))
        first_max = max((value[1] for value in first.rows.values()), default=1)
        second_max = max((value[1] for value in second.rows.values()), default=1)
        scale = _lerp(_padded_scale(first_max), _padded_scale(second_max), progress)
        displayed_max = max((row.points for row in drivers), default=1.0)
        return FrameState(
            "transition",
            first.season,
            second.season,
            progress,
            max(scale, displayed_max),
            tuple(drivers),
        )


def smootherstep(value: float) -> float:
    """Monotonic ease-in-out on the inclusive unit interval."""

    value = min(1.0, max(0.0, value))
    eased = value * value * value * (value * (value * 6 - 15) + 10)
    return min(1.0, max(0.0, eased))


def _parse_snapshot(value: dict[str, Any]) -> _Snapshot:
    season = value.get("season")
    rankings = value.get("rankings")
    if not isinstance(season, int) or not isinstance(rankings, list) or not rankings:
        raise ValueError("each timeline snapshot requires an integer season and rankings")
    rows: dict[str, tuple[int, int]] = {}
    ranks = set()
    for row in rankings:
        driver_id = row.get("driver_id") if isinstance(row, dict) else None
        rank = row.get("rank") if isinstance(row, dict) else None
        points = row.get("cumulative_points") if isinstance(row, dict) else None
        if (
            not isinstance(driver_id, str)
            or not driver_id
            or not isinstance(rank, int)
            or isinstance(rank, bool)
            or rank <= 0
            or not isinstance(points, int)
            or isinstance(points, bool)
            or points < 0
        ):
            raise ValueError(f"invalid ranking row for season {season}")
        if driver_id in rows or rank in ranks:
            raise ValueError(f"duplicate driver or rank in season {season}")
        rows[driver_id] = (rank, points)
        ranks.add(rank)
    if ranks != set(range(1, len(rows) + 1)):
        raise ValueError(f"season {season} ranks must be contiguous from 1")
    return _Snapshot(season, rows)


def _lerp(first: float, second: float, progress: float) -> float:
    return first + (second - first) * progress


def _visibility(rank: float, cutoff: int) -> float:
    return min(1.0, max(0.0, cutoff + 1 - rank))


def _padded_scale(maximum: float) -> float:
    return max(1.0, maximum * 1.08)
