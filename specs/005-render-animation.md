# 005 — Render the championship animation

## Status

Implemented.

## Objective

Turn the existing cumulative ranking snapshots and driver visual-reference
dataset into a deterministic, offline-rendered bar chart race and export it as
an H.264 MP4. This increment combines the timeline engine, static frame
composition, and FFmpeg video pipeline so their shared contracts can be tested
as one vertical slice.

The increment establishes production-capable rendering, preview presets,
render metadata, and the held final leaderboard. Producing and visually
approving the final 1950–2026 1080p animation remains a separate task.

## Inputs and command

Add one command:

```powershell
uv run f1-alltime render --preset preview --drivers 15 --output output/preview.mp4
uv run f1-alltime render --preset production --drivers 15 --output output/all-time.mp4
```

The renderer reads `data/derived/rankings.json` and
`data/normalized/drivers.json` by default. It must not read raw Jolpica cache
files or make network requests. CLI options may select an inclusive season
subrange and override output path, resolution, frame rate, and timing values.
The `--drivers` parameter controls the maximum number of ranked drivers visible
in the season race and final leaderboard; it defaults to the selected preset's
configured value of 15. Reject non-positive values and values that cannot fit
legibly within the resolved canvas and layout settings before rendering.
Reject missing seasons, duplicate driver identities, missing identity
references, unsafe or missing local assets, unsupported input schema versions,
and a requested season range outside the ranking data before starting FFmpeg.

Rendering joins rows to identities by exact `driver_id` without modifying
either input. The season and source hashes already stored in the two datasets
remain the provenance boundary; rendering does not rebuild rankings or
identities implicitly.

## Configuration and presets

Store checked-in render defaults in a focused TOML configuration file. Support
two named presets:

- `preview`: 1280×720 at 30 FPS with shortened intro, transition, settle, and
  final-hold timings, intended for quick review of a selected season range;
- `production`: 1920×1080 at 60 FPS, with a 2-second intro, approximately
  110 seconds across the full 77-season 1950–2026 range, an 8-second final
  leaderboard hold, and a short fade to black.

Both presets show 15 ranked drivers by default plus a small overscan set used
for smooth entry and exit. The `--drivers` CLI parameter overrides that visible
count without changing the checked-in preset. Exact transition and settle
durations must be explicit in the configuration, not inferred from frame rate.
CLI overrides apply only to the current invocation and the fully resolved
settings are recorded in the render manifest.

Use `uv` for all Python dependency changes. The system FFmpeg executable is an
external prerequisite and must not be downloaded or bundled by the command.

## Timeline

Build a frame-rate-independent timeline measured in seconds and sample it at
integer frame indices. For each adjacent pair of selected season snapshots:

1. hold the earlier endpoint for its configured settle interval;
2. interpolate cumulative points, vertical rank coordinates, opacity, and the
   padded horizontal scale with one documented monotonic ease-in-out function;
3. land exactly on the later ranking snapshot at the transition endpoint.

Interpolated cumulative points are presentation values only. Display them as
rounded integers while preserving exact integer values at season endpoints.
Continuously interpolate each driver's vertical rank coordinate so overtakes
are visible. Drivers entering the visible region begin below the final visible
slot and fade in; departing drivers continue moving and fade out. Include the
configured overscan rows when deciding visibility so the top-15 boundary does
not pop.

The scale maximum must never fall below the largest displayed interpolated
score and must change smoothly rather than snap between seasons. Empty input,
non-increasing seasons, non-finite values, and inconsistent endpoint rankings
are errors.

The timeline includes distinct intro, season-race, final-leaderboard hold, and
fade phases. Selecting a subrange starts at the exact first selected season
snapshot; it does not recompute cumulative totals from zero. Frame count and
duration derive deterministically from the resolved settings, with no
wall-clock-dependent content.

## Static frame renderer

Render through Matplotlib's non-interactive Agg backend using the bundled
Atkinson Hyperlegible Next font and local SVG flags. Every sampled timeline
state must be renderable independently to an RGB frame of the configured pixel
dimensions.

The season-race composition follows `DESIGN.md`:

- near-black navy background, warm off-white primary text, muted secondary
  text, and a restrained red accent;
- title `Formula 1 — The All-Time Championship` at top left and a prominent
  right-aligned year;
- up to the configured visible driver count in horizontal bars, each with rank,
  local flag, stable display name, and cumulative total;
- bar colors supplied by the identity dataset, a zero baseline, and a padded
  smoothly animated scale;
- tabular numerals and contrast-aware placement of totals inside or outside
  short bars;
- a minimal bottom progress treatment for the selected start and end seasons;
- safe margins suitable for 16:9 video and compression.

Flags and written labels must remain present so color is never the only carrier
of identity. Text, flags, and totals must not overlap or clip at either preset's
resolution. The renderer may use restrained static background decoration, but
must not add trademarks, constructor branding, portraits, sound, or effects
that reduce label clarity.

After the final season transition, render a cleaner final leaderboard from the
same final snapshot records. Hold it for the configured duration, then fade to
black. Do not calculate or copy a separate set of ending ranks.

## FFmpeg export

Before rendering frames, locate the configured FFmpeg executable and verify
that it can run. If unavailable, fail with a concise PowerShell-friendly setup
hint and do not create a partial final video.

Stream raw RGB frames to one FFmpeg process through standard input; do not
write every frame to disk. Encode a constant-frame-rate MP4 using `libx264`,
`yuv420p`, and fast-start metadata. CRF and encoder preset are configurable.
An opt-in debug setting may save explicitly selected frames as PNGs for visual
review and golden tests, but is not the normal export path.

Write the video to a temporary sibling path and move it into place only after
FFmpeg exits successfully and the output passes basic probing. A failed render
must preserve an existing output video and manifest. Surface broken pipes and
FFmpeg diagnostics without dumping unbounded process output.

## Render manifest

After successful export, atomically write a JSON manifest beside the MP4. It
contains at least:

- manifest schema version and application version;
- resolved preset and every effective render setting;
- ranking and identity input paths, schema versions, season range, and recorded
  source hashes;
- frame width, height, pixel format, FPS, frame count, and duration;
- visible and overscan row counts;
- font and referenced flag asset hashes;
- FFmpeg version and effective encoding options;
- output filename, byte size, and SHA-256.

The manifest must contain no current timestamp or machine-specific absolute
path. Identical inputs and settings must produce the same timeline states and
RGB frame sequence. Bit-identical MP4 bytes across different FFmpeg builds are
not required.

## Tests and review artifacts

Automated tests remain offline and use compact fictional ranking and identity
fixtures. Cover:

- exact season endpoints, monotonic easing, and deterministic frame counts;
- continuously moving rank coordinates during overtakes;
- entry, exit, opacity, overscan, and scale behavior around the visible cutoff;
- subrange rendering without resetting cumulative totals;
- identity joins and aggregated validation failures for missing references or
  assets;
- deterministic key frames at intro, transition, endpoint, and final
  leaderboard phases, compared with perceptual hashes using a documented
  tolerance rather than cross-platform pixel equality;
- label and flag bounds at preview and production resolutions, including
  supported non-default visible driver counts;
- FFmpeg absence and encoder failure without replacing existing outputs;
- a short low-resolution FFmpeg smoke render, skipped with an explicit reason
  when FFmpeg is unavailable, that verifies codec, dimensions, frame rate,
  duration, final hold, output hash, and manifest fields.

Commit a small, deliberately chosen set of debug key frames or golden
references only when needed for regression review; do not commit generated
videos or a full frame sequence.

## Documentation

Update the Windows/PowerShell documentation and README with:

1. required `uv` synchronization after dependency changes;
2. FFmpeg installation and `ffmpeg -version` verification;
3. preview, selected-season, production, and custom driver-count render
   examples;
4. input, output, manifest, and optional debug-frame locations;
5. the distinction between deterministic frame content and FFmpeg-build-
   dependent MP4 bytes;
6. recovery behavior after validation, rendering, or encoding failure.

## Out of scope

- Fetching or refreshing Jolpica data during rendering.
- Changing scoring, tie-breaking, ranking, identity, nationality, palette, flag,
  or font data.
- Producing or approving the final distributable 1950–2026 animation.
- Manual historical-data audit, editorial visual polish, performance profiling,
  or quality sign-off beyond the specified tests and review frames.
- Audio, narration, subtitles, portraits, constructor branding, interactive web
  output, or a general-purpose animation framework.
- Bit-identical MP4 output across operating systems or FFmpeg versions.

## Acceptance criteria

- One documented command renders either preset entirely from the existing
  ranking, identity, font, and flag artifacts without network access.
- Timeline interpolation is frame-rate-independent, deterministic, monotonic,
  and exact at every season endpoint; visible overtakes and boundary crossings
  do not pop.
- Preview frames are 1280×720 at 30 FPS and production frames are 1920×1080 at
  60 FPS by default. The `--drivers` parameter deterministically controls the
  visible driver count, defaults to 15, rejects counts that cannot fit the
  selected layout, and preserves readable unclipped labels, flags, and totals.
- The final leaderboard uses the exact last selected ranking snapshot, holds for
  the configured duration, and fades to black.
- FFmpeg exports a probed constant-frame-rate H.264/yuv420p fast-start MP4 by
  streaming frames rather than materializing the sequence.
- Validation or export failure leaves any previous video and manifest intact.
- The atomic manifest records sufficient inputs, hashes, settings, assets, and
  encoder details to reproduce the same rankings, timeline, and frame sequence.
- Offline unit, golden-frame, and optional FFmpeg smoke tests cover the full
  rendering path at a small scale.
- No final production video, historical audit, audio, or interactive renderer is
  introduced by this increment.
