# Formula 1 All-Time Championship Animation

Python tools for acquiring Formula 1 championship data, building cumulative
fictional rankings, and rendering the all-time championship animation.

## Rendering prerequisite

Rendering requires a system installation of FFmpeg that includes both
`ffmpeg.exe` and `ffprobe.exe`. Add the FFmpeg `bin` directory to `PATH`, open a
new PowerShell window, and verify the installation before running `render`:

```powershell
ffmpeg -version
ffprobe -version
```

Data acquisition, ranking generation, identity generation, and automated tests
do not require FFmpeg. See the [Windows setup guide](docs/setup-windows.md) for
the complete setup and rendering instructions.

## Quick start

```powershell
uv python install 3.15
uv sync
uv run pytest
uv run f1-alltime fetch --from 1950 --to 2026
uv run f1-alltime build-rankings --from 1950 --to 2026
uv run f1-alltime build-identities --from 1950 --to 2026
uv run f1-alltime render --preset preview --drivers 15 --output output/preview.mp4
```

Cached responses are written to `data/raw/jolpica/`. Refresh any season or range
with the same command and the `--refresh` option.
Ranking output is written to `data/derived/rankings.json`.
The separate visual identity reference is written to
`data/normalized/drivers.json`. It contains names, nationality keys, local flag
references, and accessible colors keyed by `driver_id`; ranking rows remain
unchanged and contain no presentation fields.

The `render` command joins these datasets locally and streams RGB frames to
FFmpeg. Preview defaults to 1280×720 at 30 FPS; production defaults to
1920×1080 at 60 FPS. Use `--drivers` to choose the visible leaderboard size
and `--from`/`--to` for a shorter season range:

```powershell
uv run f1-alltime render --preset preview --drivers 10 --from 2000 --to 2010 --output output/preview.mp4
uv run f1-alltime render --preset production --drivers 15 --output output/all-time.mp4
```

FFmpeg and FFprobe must be on `PATH`; verify them with `ffmpeg -version` and
`ffprobe -version`. A successful render creates an MP4 and adjacent
`.manifest.json`. Frame content is deterministic for identical inputs and
settings, but MP4 bytes can differ between FFmpeg builds.
The command prints its resolved render plan before encoding, then reports the
completed and total frame counts periodically while frames are streamed.

See [the Windows setup guide](docs/setup-windows.md),
[the project design](DESIGN.md) and the delta specifications in `/specs` for details.

Jolpica data is governed by Jolpica's own terms; the application source is MIT
licensed.

