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

Final duration/persistence gate (HEAD before commit 28f982f)

- `render.py` now persists both `video_duration_ms` and `container_duration_ms` in `mix_config_json`.
- `assembly.py` reloads `container_duration_ms` into each clip record before `timeline_duration_ms`, with the prior video-only fallback retained for old rows.
- `recap_ingest.py` uses the shared `run_cancellable_subprocess` fallback, whose spawn path sets `stdin=subprocess.DEVNULL`.
- True FFmpeg integration covered eight 1.28 s, 25 fps clips through render, DB persistence/reload, and assembly. Measured each clip as video 1267 ms, audio/container 1280 ms. Final measured video 10233 ms, audio/container 10261 ms. The old 10136 ms expectation is explicitly rejected and 10240 ms is accepted within 80 ms.

Exact validation

- `rtk .venv/bin/ruff check engine/frameflow/services/recap/{assembly,render}.py engine/frameflow/media/recap_ingest.py tests/engine/{media/test_recap_ffmpeg,test_recap_assembly,test_recap_render,test_child_stdin}.py` -> `All checks passed!`
- `rtk .venv/bin/pytest -q tests/engine/test_recap*.py tests/engine/media/test_recap_ffmpeg.py tests/engine/test_sources.py tests/engine/test_child_stdin.py --tb=short` -> `155 passed in 37.72s`
