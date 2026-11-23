"""Command-line interface for acquiring Jolpica standings."""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable, Sequence, TextIO

from .acquisition import AcquisitionError, JolpicaClient
from .cache import CacheStore
from .config import AcquisitionSettings
from .identity import (
    IdentityValidationError,
    build_identities_from_cache,
    write_identities,
)
from .source_models import SourceValidationError
from .scoring import build_rankings_from_cache, write_rankings
from .render import (
    FrameRenderer,
    RenderValidationError,
    build_timeline,
    load_render_inputs,
    load_render_settings,
)
from .video import VideoExportError, render_video


class FrameProgress:
    """Print throttled completed-frame progress for interactive CLI renders."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        stream: TextIO = sys.stdout,
        interval_seconds: float = 1.0,
        interactive: bool | None = None,
    ) -> None:
        self.clock = clock
        self.stream = stream
        self.interval_seconds = interval_seconds
        self.interactive = (
            bool(getattr(stream, "isatty", lambda: False)())
            if interactive is None
            else interactive
        )
        self.last_reported_at: float | None = None
        self.previous_width = 0
        self.line_open = False

    def __call__(self, completed: int, total: int) -> None:
        now = self.clock()
        should_report = (
            completed == 1
            or completed == total
            or self.last_reported_at is None
            or now - self.last_reported_at >= self.interval_seconds
        )
        if not should_report:
            return
        percentage = 100 if total == 0 else int(completed * 100 / total)
        message = f"rendered {completed}/{total} frames ({percentage}%)"
        if self.interactive:
            padded = message.ljust(self.previous_width)
            ending = "\n" if completed == total else ""
            self.stream.write(f"\r{padded}{ending}")
            self.stream.flush()
            self.previous_width = len(message)
            self.line_open = completed != total
        else:
            print(message, file=self.stream, flush=True)
        self.last_reported_at = now

    def finish_line(self) -> None:
        if not self.line_open:
            return
        self.stream.write("\n")
        self.stream.flush()
        self.line_open = False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="f1-alltime")
    subparsers = parser.add_subparsers(dest="command", required=True)

    fetch = subparsers.add_parser("fetch", help="Fetch and cache season standings")
    _add_common_options(fetch)
    fetch.add_argument("--from", dest="start_season", type=int, default=1950)
    fetch.add_argument("--to", dest="end_season", type=int, default=2026)
    fetch.add_argument("--refresh", action="store_true")

    rankings = subparsers.add_parser(
        "build-rankings", help="Build cumulative fictional rankings from cached seasons"
    )
    rankings.add_argument("--cache-dir", type=Path, default=Path("data/raw/jolpica"))
    rankings.add_argument("--output", type=Path, default=Path("data/derived/rankings.json"))
    rankings.add_argument("--from", dest="start_season", type=int, default=1950)
    rankings.add_argument("--to", dest="end_season", type=int, default=2026)

    identities = subparsers.add_parser(
        "build-identities", help="Build the separate driver visual reference dataset"
    )
    identities.add_argument("--cache-dir", type=Path, default=Path("data/raw/jolpica"))
    identities.add_argument(
        "--output", type=Path, default=Path("data/normalized/drivers.json")
    )
    identities.add_argument("--from", dest="start_season", type=int, default=1950)
    identities.add_argument("--to", dest="end_season", type=int, default=2026)
    identities.add_argument(
        "--identity-config", type=Path, default=Path("config/identity.toml")
    )
    identities.add_argument(
        "--identity-overrides",
        type=Path,
        default=Path("config/identity-overrides.toml"),
    )
    identities.add_argument("--assets-root", type=Path, default=Path("."))
    identities.add_argument(
        "--asset-manifest", type=Path, default=Path("assets/manifest.json")
    )

    render = subparsers.add_parser(
        "render", help="Render the cumulative championship animation"
    )
    render.add_argument("--preset", choices=("preview", "production"), default="preview")
    render.add_argument("--drivers", type=int)
    render.add_argument("--from", dest="start_season", type=int)
    render.add_argument("--to", dest="end_season", type=int)
    render.add_argument("--width", type=int)
    render.add_argument("--height", type=int)
    render.add_argument("--fps", type=int)
    render.add_argument("--intro-seconds", type=float)
    render.add_argument("--transition-seconds", type=float)
    render.add_argument("--settle-seconds", type=float)
    render.add_argument("--final-hold-seconds", type=float)
    render.add_argument("--fade-seconds", type=float)
    render.add_argument("--rankings", type=Path, default=Path("data/derived/rankings.json"))
    render.add_argument("--identities", type=Path, default=Path("data/normalized/drivers.json"))
    render.add_argument("--render-config", type=Path, default=Path("config/render.toml"))
    render.add_argument("--assets-root", type=Path, default=Path("."))
    render.add_argument("--asset-manifest", type=Path, default=Path("assets/manifest.json"))
    render.add_argument("--output", type=Path, default=Path("output/preview.mp4"))
    render.add_argument("--manifest", type=Path)
    return parser


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cache-dir", type=Path, default=Path("data/raw/jolpica"))
    parser.add_argument("--base-url", default="https://api.jolpi.ca/ergast/f1")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--max-attempts", type=int, default=4)
    parser.add_argument("--request-interval", type=float, default=0.3)


def _settings(args: argparse.Namespace) -> AcquisitionSettings:
    return AcquisitionSettings(
        base_url=args.base_url,
        cache_dir=args.cache_dir,
        timeout_seconds=args.timeout,
        max_attempts=args.max_attempts,
        request_interval_seconds=args.request_interval,
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    progress: FrameProgress | None = None
    try:
        if args.command == "build-rankings":
            rankings = build_rankings_from_cache(
                args.cache_dir, args.start_season, args.end_season
            )
            sha256 = write_rankings(args.output, rankings)
            print(f"saved {args.output} sha256={sha256}")
            return 0
        if args.command == "build-identities":
            result = build_identities_from_cache(
                args.cache_dir,
                args.start_season,
                args.end_season,
                config_path=args.identity_config,
                overrides_path=args.identity_overrides,
                assets_root=args.assets_root,
                manifest_path=args.asset_manifest,
            )
            for warning in result.warnings:
                print(f"warning: {warning}", file=sys.stderr)
            sha256 = write_identities(args.output, result.dataset)
            print(
                f"saved {args.output} drivers={len(result.dataset['drivers'])} "
                f"warnings={len(result.warnings)} sha256={sha256}"
            )
            return 0
        if args.command == "render":
            settings = load_render_settings(
                args.render_config,
                args.preset,
                visible_drivers=args.drivers,
                width=args.width,
                height=args.height,
                fps=args.fps,
            )
            timing_overrides = {
                field: getattr(args, option)
                for field, option in (
                    ("intro_seconds", "intro_seconds"),
                    ("transition_seconds", "transition_seconds"),
                    ("settle_seconds", "settle_seconds"),
                    ("final_hold_seconds", "final_hold_seconds"),
                    ("fade_seconds", "fade_seconds"),
                )
                if getattr(args, option) is not None
            }
            if timing_overrides:
                settings = replace(settings, **timing_overrides)
            inputs = load_render_inputs(
                args.rankings,
                args.identities,
                args.assets_root,
                args.asset_manifest,
                args.start_season,
                args.end_season,
            )
            timeline = build_timeline(inputs, settings)
            renderer = FrameRenderer(settings, inputs, args.assets_root)
            manifest_path = args.manifest or args.output.with_suffix(".manifest.json")
            _print_render_plan(args, settings, inputs, timeline.frame_count)
            print("starting FFmpeg encoding...", flush=True)
            progress = FrameProgress()
            manifest = render_video(
                args.output,
                manifest_path,
                settings,
                inputs,
                timeline,
                renderer,
                progress=progress,
            )
            print(
                f"saved {args.output} frames={timeline.frame_count} "
                f"sha256={manifest['output']['sha256']} manifest={manifest_path}"
            )
            return 0
        settings = _settings(args)
        store = CacheStore(settings.cache_dir)
        return _fetch_seasons(args, settings, store)
    except (
        AcquisitionError,
        IdentityValidationError,
        RenderValidationError,
        SourceValidationError,
        VideoExportError,
        ValueError,
        OSError,
    ) as error:
        if progress is not None:
            progress.finish_line()
        print(f"error: {error}", file=sys.stderr)
        return 1


def _fetch_seasons(
    args: argparse.Namespace, settings: AcquisitionSettings, store: CacheStore
) -> int:
    if args.end_season < args.start_season:
        raise ValueError("--to must be greater than or equal to --from")
    failures: list[tuple[int, str]] = []
    with JolpicaClient(settings) as client:
        for season in range(args.start_season, args.end_season + 1):
            if store.has_season(season) and not args.refresh:
                print(f"{season}: cached ({store.season_path(season)})")
                continue
            try:
                fetched = client.fetch_season(season)
                result = store.save(fetched)
                print(f"{season}: saved {result.path} sha256={result.sha256}")
            except (AcquisitionError, SourceValidationError, OSError) as error:
                failures.append((season, str(error)))
                print(f"{season}: failed: {error}", file=sys.stderr)
    if failures:
        print(f"error: {len(failures)} season(s) failed", file=sys.stderr)
        return 1
    return 0


def _print_render_plan(
    args: argparse.Namespace,
    settings: object,
    inputs: object,
    frame_count: int,
) -> None:
    snapshots = inputs.snapshots
    duration = frame_count / settings.fps
    print("render plan:")
    print(f"  preset: {settings.preset}")
    print(f"  seasons: {snapshots[0]['season']}–{snapshots[-1]['season']}")
    print(f"  output: {args.output}")
    print(f"  video: {settings.width}x{settings.height} at {settings.fps} FPS")
    print(f"  visible drivers: {settings.visible_drivers}")
    print(f"  frames: {frame_count} ({duration:.2f} seconds)", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
