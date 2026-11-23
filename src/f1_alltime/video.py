"""FFmpeg streaming export and deterministic render manifests."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from .cache import _write_bytes_atomic, canonical_json_bytes
from .render import FrameRenderer, RenderInputs, RenderSettings
from .timeline import Timeline


MANIFEST_SCHEMA_VERSION = 1


class VideoExportError(RuntimeError):
    """Raised when FFmpeg cannot produce a validated video."""


def render_video(
    output_path: Path,
    manifest_path: Path,
    settings: RenderSettings,
    inputs: RenderInputs,
    timeline: Timeline,
    renderer: FrameRenderer,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    ffmpeg = shutil.which(settings.ffmpeg)
    if ffmpeg is None:
        raise VideoExportError(
            f"FFmpeg executable {settings.ffmpeg!r} was not found. Install FFmpeg "
            "and confirm `ffmpeg -version` works in PowerShell."
        )
    version = _ffmpeg_version(ffmpeg)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.stem}.", suffix=".mp4", dir=output_path.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{settings.width}x{settings.height}",
        "-framerate", str(settings.fps), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", settings.encoder_preset,
        "-crf", str(settings.crf), "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", "-metadata", "creation_time=",
        str(temporary),
    ]
    try:
        with tempfile.TemporaryFile() as diagnostics:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=diagnostics)
            try:
                assert process.stdin is not None
                for index, frame in enumerate(timeline.frames(), start=1):
                    process.stdin.write(renderer.render(frame))
                    if progress is not None:
                        progress(index, timeline.frame_count)
                process.stdin.close()
                return_code = process.wait()
            except (BrokenPipeError, OSError) as error:
                _stop_process(process)
                diagnostics.seek(0)
                detail = diagnostics.read().decode("utf-8", errors="replace")[-4000:]
                raise VideoExportError(f"FFmpeg stream failed: {detail or error}") from error
            except BaseException:
                _stop_process(process)
                raise
            if return_code != 0:
                diagnostics.seek(0)
                detail = diagnostics.read().decode("utf-8", errors="replace")[-4000:]
                raise VideoExportError(
                    f"FFmpeg exited with status {return_code}: {detail.strip()}"
                )
        _probe_video(temporary, settings, timeline)
        output_hash = hashlib.sha256(temporary.read_bytes()).hexdigest()
        manifest = _manifest(
            output_path,
            settings,
            inputs,
            timeline,
            version,
            temporary.stat().st_size,
            output_hash,
        )
        manifest_bytes = canonical_json_bytes(manifest)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_descriptor, manifest_name = tempfile.mkstemp(
            prefix=f".{manifest_path.name}.", suffix=".tmp", dir=manifest_path.parent
        )
        manifest_temporary = Path(manifest_name)
        try:
            with os.fdopen(manifest_descriptor, "wb") as file:
                file.write(manifest_bytes)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, output_path)
            os.replace(manifest_temporary, manifest_path)
        finally:
            manifest_temporary.unlink(missing_ok=True)
        return manifest
    finally:
        original_error = sys.exception()
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            if original_error is None:
                raise


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.stdin is not None and not process.stdin.closed:
        try:
            process.stdin.close()
        except OSError:
            pass
    try:
        process.wait(timeout=5)
        return
    except subprocess.TimeoutExpired:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _ffmpeg_version(ffmpeg: str) -> str:
    result = subprocess.run(
        [ffmpeg, "-version"], capture_output=True, text=True, check=False, timeout=15
    )
    if result.returncode != 0:
        raise VideoExportError(f"FFmpeg cannot run: {result.stderr.strip()}")
    return result.stdout.splitlines()[0].strip()


def _probe_video(path: Path, settings: RenderSettings, timeline: Timeline) -> None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        if not path.is_file() or path.stat().st_size == 0:
            raise VideoExportError("FFmpeg produced no output")
        return
    result = subprocess.run(
        [
            ffprobe, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,width,height,pix_fmt,avg_frame_rate,nb_frames",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, check=False, timeout=30,
    )
    try:
        stream = json.loads(result.stdout)["streams"][0]
    except (json.JSONDecodeError, KeyError, IndexError) as error:
        raise VideoExportError(f"could not probe rendered video: {result.stderr.strip()}") from error
    expected_rate = f"{settings.fps}/1"
    failures = []
    for key, expected in (
        ("codec_name", "h264"), ("width", settings.width),
        ("height", settings.height), ("pix_fmt", "yuv420p"),
        ("avg_frame_rate", expected_rate),
    ):
        if stream.get(key) != expected:
            failures.append(f"{key}={stream.get(key)!r}, expected {expected!r}")
    frames = stream.get("nb_frames")
    if frames not in (None, "N/A") and int(frames) != timeline.frame_count:
        failures.append(f"nb_frames={frames}, expected {timeline.frame_count}")
    if failures:
        raise VideoExportError("rendered video probe failed: " + "; ".join(failures))


def _manifest(
    output_path: Path,
    settings: RenderSettings,
    inputs: RenderInputs,
    timeline: Timeline,
    ffmpeg_version: str,
    size: int,
    output_hash: str,
) -> dict[str, Any]:
    effective = asdict(settings)
    effective["font_path"] = settings.font_path.as_posix()
    ranking_sources = [
        {"season": row["season"], "source_sha256": row["source_sha256"]}
        for row in inputs.snapshots
    ]
    try:
        version = importlib.metadata.version("f1-alltime")
    except importlib.metadata.PackageNotFoundError:
        version = "0.0.0"
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "application_version": version,
        "preset": settings.preset,
        "settings": effective,
        "inputs": {
            "rankings": inputs.rankings_path.name,
            "rankings_schema_version": inputs.ranking_schema_version,
            "rankings_sha256": inputs.rankings_hash,
            "identities": inputs.identities_path.name,
            "identities_schema_version": inputs.identity_schema_version,
            "identities_sha256": inputs.identities_hash,
            "source_seasons": ranking_sources,
        },
        "video": {
            "width": settings.width,
            "height": settings.height,
            "pixel_format": "yuv420p",
            "fps": settings.fps,
            "frame_count": timeline.frame_count,
            "duration_seconds": timeline.frame_count / settings.fps,
            "visible_drivers": settings.visible_drivers,
            "overscan": settings.overscan,
        },
        "assets": dict(sorted(inputs.asset_hashes.items())),
        "encoder": {
            "ffmpeg_version": ffmpeg_version,
            "codec": "libx264",
            "crf": settings.crf,
            "preset": settings.encoder_preset,
            "constant_frame_rate": True,
            "fast_start": True,
        },
        "output": {
            "filename": output_path.name,
            "byte_size": size,
            "sha256": output_hash,
        },
    }
