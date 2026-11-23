"""Validated render inputs, settings, and Matplotlib/Agg frame composition."""

from __future__ import annotations

import hashlib
import io
import json
import math
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.font_manager as font_manager
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from PIL import Image
from reportlab.graphics import renderPM
from svglib.svglib import svg2rlg

from .timeline import FrameState, Timeline, TimelineSettings


class RenderValidationError(ValueError):
    """Raised when render configuration or local inputs are invalid."""


@dataclass(frozen=True)
class RenderSettings:
    preset: str
    width: int
    height: int
    fps: int
    visible_drivers: int
    overscan: int
    intro_seconds: float
    transition_seconds: float
    settle_seconds: float
    final_hold_seconds: float
    fade_seconds: float
    background: str
    primary_text: str
    secondary_text: str
    accent: str
    font_path: Path
    ffmpeg: str
    crf: int
    encoder_preset: str

    def timeline_settings(self) -> TimelineSettings:
        return TimelineSettings(
            fps=self.fps,
            visible_drivers=self.visible_drivers,
            overscan=self.overscan,
            intro_seconds=self.intro_seconds,
            transition_seconds=self.transition_seconds,
            settle_seconds=self.settle_seconds,
            final_hold_seconds=self.final_hold_seconds,
            fade_seconds=self.fade_seconds,
        )


@dataclass(frozen=True)
class RenderInputs:
    rankings_path: Path
    identities_path: Path
    rankings_hash: str
    identities_hash: str
    ranking_schema_version: int
    identity_schema_version: int
    snapshots: tuple[dict[str, Any], ...]
    identities: dict[str, dict[str, Any]]
    source_seasons: tuple[dict[str, Any], ...]
    asset_hashes: dict[str, str]


def load_render_settings(
    path: Path,
    preset: str,
    *,
    visible_drivers: int | None = None,
    width: int | None = None,
    height: int | None = None,
    fps: int | None = None,
) -> RenderSettings:
    try:
        with path.open("rb") as file:
            document = tomllib.load(file)
    except FileNotFoundError as error:
        raise RenderValidationError(f"missing render configuration: {path}") from error
    except tomllib.TOMLDecodeError as error:
        raise RenderValidationError(f"invalid render configuration {path}: {error}") from error
    if document.get("schema_version") != 1:
        raise RenderValidationError("render configuration schema_version must be 1")
    common = document.get("common")
    presets = document.get("presets")
    selected = presets.get(preset) if isinstance(presets, dict) else None
    if not isinstance(common, dict) or not isinstance(selected, dict):
        raise RenderValidationError(f"unknown render preset: {preset}")
    values = {**common, **selected}
    if visible_drivers is not None:
        values["visible_drivers"] = visible_drivers
    if width is not None:
        values["width"] = width
    if height is not None:
        values["height"] = height
    if fps is not None:
        values["fps"] = fps
    try:
        settings = RenderSettings(
            preset=preset,
            width=int(values["width"]),
            height=int(values["height"]),
            fps=int(values["fps"]),
            visible_drivers=int(values["visible_drivers"]),
            overscan=int(values["overscan"]),
            intro_seconds=float(values["intro_seconds"]),
            transition_seconds=float(values["transition_seconds"]),
            settle_seconds=float(values["settle_seconds"]),
            final_hold_seconds=float(values["final_hold_seconds"]),
            fade_seconds=float(values["fade_seconds"]),
            background=str(values["background"]),
            primary_text=str(values["primary_text"]),
            secondary_text=str(values["secondary_text"]),
            accent=str(values["accent"]),
            font_path=Path(str(values["font_path"])),
            ffmpeg=str(values["ffmpeg"]),
            crf=int(values["crf"]),
            encoder_preset=str(values["encoder_preset"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RenderValidationError(f"invalid render setting: {error}") from error
    _validate_settings(settings)
    return settings


def load_render_inputs(
    rankings_path: Path,
    identities_path: Path,
    assets_root: Path,
    manifest_path: Path,
    start_season: int | None = None,
    end_season: int | None = None,
) -> RenderInputs:
    ranking_data, ranking_raw = _read_json(rankings_path, "rankings")
    identity_data, identity_raw = _read_json(identities_path, "identities")
    errors = []
    if ranking_data.get("schema_version") != 2:
        errors.append("ranking schema_version must be 2")
    if identity_data.get("schema_version") != 1:
        errors.append("identity schema_version must be 1")
    snapshots = ranking_data.get("seasons")
    drivers = identity_data.get("drivers")
    if not isinstance(snapshots, list) or not snapshots:
        errors.append("rankings must contain non-empty seasons")
        snapshots = []
    if not isinstance(drivers, list):
        errors.append("identities must contain a driver list")
        drivers = []

    identities: dict[str, dict[str, Any]] = {}
    for row in drivers:
        driver_id = row.get("driver_id") if isinstance(row, dict) else None
        if not isinstance(driver_id, str) or not driver_id:
            errors.append("identity contains an invalid driver_id")
        elif driver_id in identities:
            errors.append(f"duplicate identity for {driver_id}")
        else:
            identities[driver_id] = row

    if snapshots:
        available = [value.get("season") for value in snapshots]
        if not all(isinstance(value, int) for value in available):
            errors.append("ranking seasons must be integers")
        else:
            first = available[0] if start_season is None else start_season
            last = available[-1] if end_season is None else end_season
            if last < first:
                errors.append("--to must be greater than or equal to --from")
            selected = [row for row in snapshots if first <= row["season"] <= last]
            expected = list(range(first, last + 1))
            if [row["season"] for row in selected] != expected:
                errors.append(f"requested season range {first}–{last} is incomplete")
            snapshots = selected

    referenced = {
        row.get("driver_id")
        for snapshot in snapshots
        for row in snapshot.get("rankings", [])
        if isinstance(row, dict)
    }
    for driver_id in sorted(referenced - set(identities)):
        errors.append(f"missing identity reference for {driver_id}")

    identity_sources = {
        row.get("season"): row.get("source_sha256")
        for row in identity_data.get("source_seasons", [])
        if isinstance(row, dict)
    }
    for snapshot in snapshots:
        season = snapshot.get("season")
        if identity_sources and identity_sources.get(season) != snapshot.get("source_sha256"):
            errors.append(f"source hash mismatch between rankings and identities for {season}")

    manifest, _ = _read_json(manifest_path, "asset manifest")
    declared = manifest.get("files") if manifest.get("schema_version") == 1 else None
    if not isinstance(declared, dict):
        errors.append("asset manifest schema_version must be 1")
        declared = {}
    required_paths = {"assets/fonts/AtkinsonHyperlegibleNext-Variable.ttf"}
    for driver_id in referenced & set(identities):
        flag_path = identities[driver_id].get("flag_path")
        if not isinstance(flag_path, str) or not flag_path.startswith("assets/flags/"):
            errors.append(f"invalid flag path for {driver_id}")
        else:
            required_paths.add(flag_path)
    asset_hashes = {}
    for relative in sorted(required_paths):
        path = assets_root / relative
        if not path.is_file():
            errors.append(f"missing render asset: {relative}")
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if declared.get(relative) != actual:
            errors.append(f"asset hash mismatch: {relative}")
        else:
            asset_hashes[relative] = actual

    if errors:
        raise RenderValidationError("render input validation failed: " + "; ".join(errors))
    return RenderInputs(
        rankings_path,
        identities_path,
        hashlib.sha256(ranking_raw).hexdigest(),
        hashlib.sha256(identity_raw).hexdigest(),
        ranking_data["schema_version"],
        identity_data["schema_version"],
        tuple(snapshots),
        identities,
        tuple(identity_data.get("source_seasons", [])),
        asset_hashes,
    )


class FrameRenderer:
    """Compose independent RGB frames with Matplotlib's Agg canvas."""

    def __init__(self, settings: RenderSettings, inputs: RenderInputs, assets_root: Path):
        self.settings = settings
        self.inputs = inputs
        self.assets_root = assets_root
        font = assets_root / settings.font_path
        self.font = font_manager.FontProperties(fname=str(font))
        self.flags: dict[str, np.ndarray] = {}

    def render(self, state: FrameState) -> bytes:
        dpi = 100
        figure = plt.Figure(
            figsize=(self.settings.width / dpi, self.settings.height / dpi),
            dpi=dpi,
            facecolor=self.settings.background,
        )
        canvas = FigureCanvasAgg(figure)
        axes = figure.add_axes((0, 0, 1, 1), facecolor=self.settings.background)
        axes.set_xlim(0, 1)
        axes.set_ylim(0, 1)
        axes.axis("off")
        alpha = 1.0 - state.fade
        year = _display_year(state)
        title = (
            "THE FINAL LEADERBOARD"
            if state.phase in {"final", "fade"}
            else "Formula 1 — The All-Time Championship"
        )
        axes.text(
            0.055, 0.945, title, color=self.settings.primary_text, fontsize=22,
            fontproperties=self.font, fontweight=650, va="top", alpha=alpha,
        )
        axes.text(
            0.945, 0.945, year, color=self.settings.primary_text, fontsize=38,
            fontproperties=self.font, fontweight=750, ha="right", va="top", alpha=alpha,
        )
        axes.plot((0.055, 0.945), (0.885, 0.885), color=self.settings.accent, lw=2, alpha=alpha)

        top, bottom = 0.84, 0.10
        row_height = (top - bottom) / self.settings.visible_drivers
        bar_left, bar_right = 0.36, 0.93
        for driver in state.drivers:
            if driver.rank > self.settings.visible_drivers + 0.9 or driver.opacity <= 0:
                continue
            opacity = driver.opacity * alpha
            y = top - (driver.rank - 0.5) * row_height
            identity = self.inputs.identities[driver.driver_id]
            fraction = max(0.0, driver.points / max(state.scale_max, 1.0))
            width = fraction * (bar_right - bar_left)
            axes.add_patch(
                matplotlib.patches.FancyBboxPatch(
                    (bar_left, y - row_height * 0.32), width, row_height * 0.64,
                    boxstyle=f"round,pad=0,rounding_size={row_height * 0.08}",
                    linewidth=0, facecolor=identity["bar_color"], alpha=opacity,
                )
            )
            axes.text(
                0.075, y, str(max(1, round(driver.rank))), ha="right", va="center",
                color=self.settings.secondary_text, fontsize=max(8, 16 - self.settings.visible_drivers / 4),
                fontproperties=self.font, alpha=opacity,
            )
            self._add_flag(axes, identity["flag_path"], 0.105, y, opacity, row_height)
            axes.text(
                0.135, y, identity["display_name"], va="center",
                color=self.settings.primary_text, fontsize=max(8, 16 - self.settings.visible_drivers / 4),
                fontproperties=self.font, fontweight=600, alpha=opacity,
            )
            total = f"{round(driver.points):,}"
            inside = width > 0.09
            axes.text(
                bar_left + width - 0.008 if inside else bar_left + width + 0.008,
                y, total, ha="right" if inside else "left", va="center",
                color=self.settings.primary_text, fontsize=max(8, 15 - self.settings.visible_drivers / 4),
                fontproperties=self.font, alpha=opacity,
            )

        start = self.inputs.snapshots[0]["season"]
        end = self.inputs.snapshots[-1]["season"]
        current = state.next_season if state.progress >= 0.5 and state.next_season else state.season
        overall = 1.0 if end == start else (current - start) / (end - start)
        axes.plot((0.055, 0.945), (0.045, 0.045), color=self.settings.secondary_text, lw=1, alpha=0.35 * alpha)
        axes.plot((0.055, 0.055 + 0.89 * overall), (0.045, 0.045), color=self.settings.accent, lw=3, alpha=alpha)
        axes.text(0.055, 0.025, str(start), color=self.settings.secondary_text, fontsize=9, fontproperties=self.font, alpha=alpha)
        axes.text(0.945, 0.025, str(end), color=self.settings.secondary_text, fontsize=9, fontproperties=self.font, ha="right", alpha=alpha)
        canvas.draw()
        rgba = np.asarray(canvas.buffer_rgba())
        result = rgba[:, :, :3].copy().tobytes()
        plt.close(figure)
        return result

    def _add_flag(self, axes: Any, relative: str, x: float, y: float, opacity: float, row_height: float) -> None:
        image = self.flags.get(relative)
        if image is None:
            drawing = svg2rlg(io.BytesIO((self.assets_root / relative).read_bytes()))
            if drawing is None:
                raise RenderValidationError(f"could not rasterize flag: {relative}")
            scale = 96 / max(float(drawing.width), 1.0)
            drawing.scale(scale, scale)
            drawing.width *= scale
            drawing.height *= scale
            image = np.asarray(renderPM.drawToPIL(drawing, bg=0x00000000).convert("RGBA"))
            self.flags[relative] = image
        box = OffsetImage(image, zoom=max(0.08, row_height * 2.2), alpha=opacity)
        axes.add_artist(AnnotationBbox(box, (x, y), frameon=False, box_alignment=(0.5, 0.5)))


def build_timeline(inputs: RenderInputs, settings: RenderSettings) -> Timeline:
    return Timeline(inputs.snapshots, settings.timeline_settings())


def _read_json(path: Path, label: str) -> tuple[dict[str, Any], bytes]:
    try:
        raw = path.read_bytes()
        value = json.loads(raw)
    except FileNotFoundError as error:
        raise RenderValidationError(f"missing {label}: {path}") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RenderValidationError(f"invalid JSON for {label}: {path}") from error
    if not isinstance(value, dict):
        raise RenderValidationError(f"{label} must contain a JSON object")
    return value, raw


def _validate_settings(settings: RenderSettings) -> None:
    if settings.width < 320 or settings.height < 240 or settings.fps <= 0:
        raise RenderValidationError("width, height, and fps are below supported minimums")
    if settings.visible_drivers <= 0 or settings.overscan < 0:
        raise RenderValidationError("driver count must be positive and overscan non-negative")
    available_height = settings.height * 0.74
    if available_height / settings.visible_drivers < 28:
        maximum = math.floor(available_height / 28)
        raise RenderValidationError(
            f"--drivers {settings.visible_drivers} cannot fit legibly at "
            f"{settings.width}x{settings.height}; maximum is {maximum}"
        )
    if not 0 <= settings.crf <= 51:
        raise RenderValidationError("CRF must be between 0 and 51")
    settings.timeline_settings()


def _display_year(state: FrameState) -> str:
    if state.next_season is None:
        return str(state.season)
    value = state.season + (state.next_season - state.season) * state.progress
    return str(round(value))
