from __future__ import annotations

import io
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from f1_alltime.render import RenderInputs, load_render_settings
from f1_alltime.timeline import Timeline
from f1_alltime.video import VideoExportError, render_video


ROOT = Path(__file__).parents[1]


class UnusedRenderer:
    def render(self, state):
        raise AssertionError("frames must not render before the FFmpeg availability check")


class SolidRenderer:
    def __init__(self, width, height):
        self.frame = bytes((7, 17, 31)) * width * height

    def render(self, state):
        return self.frame


class FailingRenderer:
    def __init__(self, error):
        self.error = error

    def render(self, state):
        raise self.error


class FakeProcess:
    def __init__(self):
        self.stdin = io.BytesIO()
        self.returncode = None
        self.running = True
        self.events = []

    def wait(self, timeout=None):
        self.events.append(("wait", timeout))
        self.running = False
        self.returncode = 0
        return self.returncode

    def terminate(self):
        self.events.append(("terminate", None))

    def kill(self):
        self.events.append(("kill", None))


def test_missing_ffmpeg_preserves_existing_outputs(tmp_path, monkeypatch):
    output = tmp_path / "video.mp4"
    manifest = tmp_path / "video.manifest.json"
    output.write_bytes(b"existing video")
    manifest.write_bytes(b"existing manifest")
    settings = load_render_settings(
        ROOT / "config/render.toml", "preview", visible_drivers=1, width=640, height=480, fps=10
    )
    snapshots = ({"season": 2000, "rankings": [{"driver_id": "a", "rank": 1, "cumulative_points": 1}]},)
    inputs = RenderInputs(
        Path("rankings.json"), Path("drivers.json"), "a" * 64, "b" * 64,
        2, 1, snapshots, {}, (), {},
    )
    timeline = Timeline(snapshots, settings.timeline_settings())
    monkeypatch.setattr("f1_alltime.video.shutil.which", lambda value: None)

    with pytest.raises(VideoExportError, match="Install FFmpeg"):
        render_video(output, manifest, settings, inputs, timeline, UnusedRenderer())

    assert output.read_bytes() == b"existing video"
    assert manifest.read_bytes() == b"existing manifest"


@pytest.mark.parametrize("error", [RuntimeError("frame failed"), KeyboardInterrupt()])
def test_render_failure_closes_input_and_reaps_ffmpeg(tmp_path, monkeypatch, error):
    process = FakeProcess()
    monkeypatch.setattr("f1_alltime.video.shutil.which", lambda value: value)
    monkeypatch.setattr("f1_alltime.video._ffmpeg_version", lambda value: "ffmpeg test")
    monkeypatch.setattr("f1_alltime.video.subprocess.Popen", lambda *args, **kwargs: process)
    settings, inputs, timeline = _single_frame_render(tmp_path)

    with pytest.raises(type(error), match=str(error) or None):
        render_video(
            tmp_path / "video.mp4",
            tmp_path / "video.manifest.json",
            settings,
            inputs,
            timeline,
            FailingRenderer(error),
        )

    assert process.stdin.closed
    assert not process.running
    assert process.events == [("wait", 5)]
    assert not list(tmp_path.glob(".video.*.mp4"))


def test_progress_failure_closes_input_and_reaps_ffmpeg(tmp_path, monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr("f1_alltime.video.shutil.which", lambda value: value)
    monkeypatch.setattr("f1_alltime.video._ffmpeg_version", lambda value: "ffmpeg test")
    monkeypatch.setattr("f1_alltime.video.subprocess.Popen", lambda *args, **kwargs: process)
    settings, inputs, timeline = _single_frame_render(tmp_path)

    def fail_progress(completed, total):
        raise ValueError("progress failed")

    with pytest.raises(ValueError, match="progress failed"):
        render_video(
            tmp_path / "video.mp4",
            tmp_path / "video.manifest.json",
            settings,
            inputs,
            timeline,
            SolidRenderer(settings.width, settings.height),
            progress=fail_progress,
        )

    assert process.stdin.closed
    assert not process.running
    assert process.events == [("wait", 5)]
    assert not list(tmp_path.glob(".video.*.mp4"))


def _single_frame_render(tmp_path):
    settings = load_render_settings(
        ROOT / "config/render.toml", "preview", visible_drivers=1,
        width=320, height=240, fps=10,
    )
    settings = replace(
        settings,
        intro_seconds=0.1,
        final_hold_seconds=0,
        fade_seconds=0,
    )
    snapshots = ({"season": 2000, "source_sha256": "c" * 64, "rankings": [
        {"driver_id": "a", "rank": 1, "cumulative_points": 1}
    ]},)
    inputs = RenderInputs(
        Path("rankings.json"), Path("drivers.json"), "a" * 64, "b" * 64,
        2, 1, snapshots, {}, (), {},
    )
    return settings, inputs, Timeline(snapshots, settings.timeline_settings())


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_short_ffmpeg_smoke_render_writes_video_and_manifest(tmp_path):
    output = tmp_path / "video.mp4"
    manifest_path = tmp_path / "video.manifest.json"
    settings = load_render_settings(
        ROOT / "config/render.toml", "preview", visible_drivers=1,
        width=320, height=240, fps=10,
    )
    settings = replace(
        settings,
        intro_seconds=0.1,
        final_hold_seconds=0.1,
        fade_seconds=0.1,
    )
    snapshots = ({"season": 2000, "source_sha256": "c" * 64, "rankings": [
        {"driver_id": "a", "rank": 1, "cumulative_points": 1}
    ]},)
    inputs = RenderInputs(
        Path("rankings.json"), Path("drivers.json"), "a" * 64, "b" * 64,
        2, 1, snapshots, {}, (), {},
    )
    timeline = Timeline(snapshots, settings.timeline_settings())

    manifest = render_video(
        output, manifest_path, settings, inputs, timeline,
        SolidRenderer(settings.width, settings.height),
    )

    assert output.stat().st_size > 0
    assert manifest_path.is_file()
    assert manifest["video"]["frame_count"] == 3
    assert manifest["video"]["width"] == 320
    assert manifest["output"]["sha256"]
