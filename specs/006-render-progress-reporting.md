# 006 — Report render plans and frame progress

## Status

Implemented.

## Objective

Make long renders easier to understand and monitor without introducing a
logging framework or changing rendered output.

## Behavior

After input validation and before starting FFmpeg, the `render` command prints
a concise plan containing:

- selected preset and season range;
- output path;
- resolution and FPS;
- visible driver count;
- total frame count and expected video duration;
- FFmpeg encoding start.

While frames are being rendered and streamed, print progress containing the
number of completed frames, total frames, and integer percentage. Emit the
first update after frame 1, subsequent updates at most once per second, and a
final update at the total frame count. This keeps interactive output current
without slowing production renders unnecessarily.

When standard output is an interactive terminal, write each emitted progress
update using a carriage return so it replaces the preceding progress line. Pad
shorter replacement text so no stale characters remain. The exact final-frame
update ends with a newline, allowing the completion message to begin on a clean
line. When output is redirected, piped, captured, or otherwise non-interactive,
retain newline-delimited progress records so logs remain readable.

After successful encoding and probing, retain the existing completion message
with output hash and manifest path. Errors retain the existing concise error
format.

Progress output must work when `render_video` is called without a progress
callback, so library-level callers remain quiet by default. Tests must use an
injectable clock or callback boundary and must not depend on real rendering
speed.

## Out of scope

- Estimated completion time, moving averages, or terminal progress bars.
- Configurable log levels or a general logging subsystem.
- Changing timeline, frame content, encoding, or manifest data.

## Acceptance criteria

- The CLI reports the complete render plan before FFmpeg starts.
- Progress reports frame 1, periodic completed-frame counts no more than once
  per second, and the exact final frame count.
- Interactive updates rewrite one terminal line and end it with a newline at
  completion; non-interactive updates remain newline-delimited.
- The total frame count reported before and during rendering matches the
  timeline and manifest.
- Direct library use remains silent unless a progress callback is supplied.
- Offline tests cover plan text, deterministic progress throttling, and both
  interactive and non-interactive output without requiring a real terminal.
