# Task 7 report

Task7 duration follow-up passed.

- `VideoStreamInfo.duration_ms` now captures stream-level ffprobe duration.
- Clip and assembly validation reject a video stream shorter than expected, even when the container or audio is longer.
- Published clip stream duration is retained in `recap_renders.mix_config_json` and assembly sums those actual durations.
- Six 1.25-second clips now assemble against the published 30fps duration rather than summing unaligned item durations.

Validation

- Ruff passed for changed engine and test files.
- 150 focused recap, FFmpeg, and source regression tests passed.
- The six fractional clip FFmpeg regression passed.

Latest gate follow-up

Assembly now uses canonical mux/container duration for concat expectations. Video stream duration remains independently checked against intended duration and rejects shortened video streams. The 8-clip 1.28s/25fps duration contract is covered. Ruff and 152 focused plus source regression tests passed.
