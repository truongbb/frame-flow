# Packaging Part A handoff

Implemented A2 findings 1 and 6 on `feat/local-providers`.

- `build_runtime.py` keeps the normal install wheel-only and hash-required. For `tts-local`, it splits exactly `antlr4-python3-runtime==4.9.3` and `encodec==0.1.1` (each requiring a sha256 hash) into a second install using `--no-binary` for only those package names. The source build is constrained by pinned `setuptools==84.2.1` and rejects version drift or unpinned lines.
- PyInstaller now has an explicit `tts-local` collection mapping and `build_runtime` rejects the unsupported `pyinstaller + tts-local` combination before deleting runtime output. The selected `pbs-uv` path remains supported.
- Added regression coverage for exact source-build splitting and hash/version rejection.

Validation:

- `uv run --offline --no-sync pytest tests/packaging -q` — 87 passed.
- `uv run --offline --no-sync ruff check packaging/scripts/build_runtime.py tests/packaging/test_build_runtime.py` — passed.
- `uv run --offline --no-sync python -m compileall -q packaging/scripts/build_runtime.py` — passed.
- No model downloads, paid API calls, or network builds were run.

Concern: a real clean build still depends on the upstream sdist build metadata being compatible with the pinned setuptools version; no runtime packaging build was run in this handoff.
