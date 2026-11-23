# 007 — Clean up FFmpeg after interrupted renders

## Status

Implemented.

## Objective

Ensure a render failure or interruption cannot leave FFmpeg running with the
temporary MP4 locked, and report the error that actually caused the render to
stop.

## Behavior

The video exporter must own the complete lifecycle of the FFmpeg process. If
frame generation, writing a frame, progress reporting, or another operation
fails before FFmpeg has exited, the exporter must close its input stream and
wait for the child process to stop. If closing the stream does not make FFmpeg
exit promptly, terminate it and wait for termination before cleaning up the
temporary output.

Cleanup must also run when rendering is interrupted, including by
`KeyboardInterrupt`. An error raised during process or temporary-file cleanup
must not replace the exception or interruption that originally stopped the
render. Existing output video and manifest files remain unchanged unless the
new render completes and passes validation.

Keep the current successful-render behavior, FFmpeg diagnostics for encoder
failures, atomic publication, and public function interface unchanged.

## Tests

Add focused unit coverage using a controlled fake process rather than a real
encoder. The tests must demonstrate that:

- an exception from frame rendering closes FFmpeg input and reaps the process;
- a progress-callback exception receives the same cleanup;
- `KeyboardInterrupt` receives the same cleanup;
- the original exception remains observable after cleanup; and
- temporary output cleanup occurs only after the child no longer owns it.

Retain the existing optional real-FFmpeg smoke test for the successful path.

## Out of scope

- Retrying failed renders or resuming at a frame boundary.
- Changing frame generation, timeline behavior, encoding settings, or progress
  frequency.
- General-purpose subprocess management abstractions.

## Acceptance criteria

- No FFmpeg child remains running after a failed or interrupted render.
- Windows can remove the temporary MP4 during failure cleanup without a file
  lock from the exporter-owned FFmpeg process.
- The initiating render exception or interruption is not masked by cleanup.
- Existing output and manifest files are preserved on failure.
- The full test suite passes through `uv`.
