from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from f1_alltime.render import (
    FrameRenderer,
    RenderValidationError,
    build_timeline,
    load_render_inputs,
    load_render_settings,
)


ROOT = Path(__file__).parents[1]


def _write_inputs(tmp_path: Path, *, missing_identity: bool = False):
    rankings = {
        "schema_version": 2,
        "from_season": 2000,
        "to_season": 2001,
        "seasons": [
            {
                "season": season,
                "source_sha256": str(season) * 16,
                "rankings": [
                    {"driver_id": "alpha", "rank": 1, "cumulative_points": 25 + season - 2000},
                    {"driver_id": "bravo", "rank": 2, "cumulative_points": 18},
                ],
            }
            for season in (2000, 2001)
        ],
    }
    identity_rows = [
        {
            "driver_id": "alpha",
            "display_name": "Alpha Driver",
            "flag_path": "assets/flags/it.svg",
            "bar_color": "#337A45",
        }
    ]
    if not missing_identity:
        identity_rows.append(
            {
                "driver_id": "bravo",
                "display_name": "Bravo Driver",
                "flag_path": "assets/flags/gb.svg",
                "bar_color": "#5B578E",
            }
        )
    identities = {
        "schema_version": 1,
        "from_season": 2000,
        "to_season": 2001,
        "source_seasons": [],
        "drivers": identity_rows,
    }
    rankings_path = tmp_path / "rankings.json"
    identities_path = tmp_path / "drivers.json"
    rankings_path.write_text(json.dumps(rankings), encoding="utf-8")
    identities_path.write_text(json.dumps(identities), encoding="utf-8")
    return rankings_path, identities_path


def test_driver_parameter_overrides_default_and_rejects_unreadable_count():
    settings = load_render_settings(ROOT / "config/render.toml", "preview", visible_drivers=10)
    assert settings.visible_drivers == 10

    with pytest.raises(RenderValidationError, match="cannot fit legibly"):
        load_render_settings(ROOT / "config/render.toml", "preview", visible_drivers=30)


def test_input_validation_reports_missing_identity(tmp_path):
    rankings, identities = _write_inputs(tmp_path, missing_identity=True)

    with pytest.raises(RenderValidationError, match="missing identity reference for bravo"):
        load_render_inputs(
            rankings,
            identities,
            ROOT,
            ROOT / "assets/manifest.json",
            2000,
            2001,
        )


def test_selected_subrange_preserves_existing_cumulative_total(tmp_path):
    rankings, identities = _write_inputs(tmp_path)
    inputs = load_render_inputs(
        rankings, identities, ROOT, ROOT / "assets/manifest.json", 2001, 2001
    )
    settings = load_render_settings(
        ROOT / "config/render.toml", "preview", visible_drivers=2, width=640, height=480, fps=10
    )

    state = build_timeline(inputs, settings).state_at(0)

    assert state.season == 2001
    assert {row.driver_id: row.points for row in state.drivers}["alpha"] == 26


def test_static_frame_is_deterministic_rgb_and_uses_configured_bounds(tmp_path):
    rankings, identities = _write_inputs(tmp_path)
    inputs = load_render_inputs(
        rankings, identities, ROOT, ROOT / "assets/manifest.json", 2000, 2001
    )
    settings = load_render_settings(
        ROOT / "config/render.toml", "preview", visible_drivers=2, width=640, height=480, fps=10
    )
    timeline = build_timeline(inputs, settings)
    renderer = FrameRenderer(settings, inputs, ROOT)

    first = renderer.render(timeline.state_at(0))
    second = renderer.render(timeline.state_at(0))

    assert len(first) == 640 * 480 * 3
    assert hashlib.sha256(first).digest() == hashlib.sha256(second).digest()
