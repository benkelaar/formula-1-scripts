from __future__ import annotations

import argparse
import io
from types import SimpleNamespace

from f1_alltime.cli import FrameProgress, _print_render_plan


class Clock:
    def __init__(self, values):
        self.values = iter(values)

    def __call__(self):
        return next(self.values)


def test_frame_progress_reports_first_periodic_and_final_frames():
    stream = io.StringIO()
    progress = FrameProgress(
        clock=Clock([0.0, 0.2, 1.0, 1.4, 1.5]),
        stream=stream,
    )

    for completed in (1, 2, 3, 4, 5):
        progress(completed, 5)

    assert stream.getvalue().splitlines() == [
        "rendered 1/5 frames (20%)",
        "rendered 3/5 frames (60%)",
        "rendered 5/5 frames (100%)",
    ]


def test_interactive_progress_rewrites_one_line_and_finishes_with_newline():
    stream = io.StringIO()
    progress = FrameProgress(
        clock=Clock([0.0, 1.0, 2.0]),
        stream=stream,
        interactive=True,
    )

    progress(1, 100)
    progress(50, 100)
    progress(100, 100)

    assert stream.getvalue() == (
        "\rrendered 1/100 frames (1%)"
        "\rrendered 50/100 frames (50%)"
        "\rrendered 100/100 frames (100%)\n"
    )


def test_interactive_progress_finishes_line_before_an_error():
    stream = io.StringIO()
    progress = FrameProgress(
        clock=Clock([0.0]),
        stream=stream,
        interactive=True,
    )

    progress(1, 100)
    progress.finish_line()
    progress.finish_line()

    assert stream.getvalue() == "\rrendered 1/100 frames (1%)\n"


def test_render_plan_reports_resolved_work(capsys):
    args = argparse.Namespace(output="output/preview.mp4")
    settings = SimpleNamespace(
        preset="preview",
        width=1280,
        height=720,
        fps=30,
        visible_drivers=10,
    )
    inputs = SimpleNamespace(
        snapshots=({"season": 2000}, {"season": 2010}),
    )

    _print_render_plan(args, settings, inputs, 900)

    assert capsys.readouterr().out == (
        "render plan:\n"
        "  preset: preview\n"
        "  seasons: 2000–2010\n"
        "  output: output/preview.mp4\n"
        "  video: 1280x720 at 30 FPS\n"
        "  visible drivers: 10\n"
        "  frames: 900 (30.00 seconds)\n"
    )
