# FrameFlow Phase 1 acceptance report

Use observed / partially verified / blocked / unverified. Result records meets / does not meet / n/a. Automated tests do not establish manual acceptance.

## Acceptance items

| Item | Platform | Status | Result | Evidence | Notes |
| --- | --- | --- | --- | --- | --- |
| PKG-01 | mac | unverified | n/a | | not run |
| PKG-02 | windows | unverified | n/a | | not run |
| PKG-03 | mac | unverified | n/a | | not run |
| PKG-03 | windows | unverified | n/a | | not run |
| PKG-04 | mac | unverified | n/a | | not run |
| PKG-04 | windows | unverified | n/a | | not run |
| PKG-05 | mac | unverified | n/a | | not run |
| PKG-05 | windows | unverified | n/a | | not run |
| PKG-06 | mac | unverified | n/a | | not run |
| PKG-06 | windows | unverified | n/a | | not run |
| PKG-07 | mac | unverified | n/a | | not run |
| PKG-07 | windows | unverified | n/a | | not run |
| PKG-08 | mac | unverified | n/a | | not run |
| PKG-08 | windows | unverified | n/a | | not run |
| PKG-09 | mac | unverified | n/a | | not run |
| PKG-09 | windows | unverified | n/a | | not run |
| PKG-10 | mac | unverified | n/a | | not run |
| PKG-10 | windows | unverified | n/a | | not run |
| PKG-11 | mac | unverified | n/a | | not run |
| PKG-11 | windows | unverified | n/a | | not run |
| PKG-12 | mac | unverified | n/a | | not run |
| PKG-12 | windows | unverified | n/a | | not run |
| PKG-13 | any | unverified | n/a | | not run |
| ACC-01 | mac | unverified | n/a | | not run |
| ACC-01 | windows | unverified | n/a | | not run |
| ACC-02 | mac | unverified | n/a | | not run |
| ACC-02 | windows | unverified | n/a | | not run |
| ACC-03 | mac | unverified | n/a | | not run |
| ACC-03 | windows | unverified | n/a | | not run |
| ACC-04 | mac | unverified | n/a | | not run |
| ACC-04 | windows | unverified | n/a | | not run |
| ACC-05 | mac | unverified | n/a | | not run |
| ACC-05 | windows | unverified | n/a | | not run |
| ACC-06 | mac | unverified | n/a | | not run |
| ACC-06 | windows | unverified | n/a | | not run |
| ACC-07 | mac | unverified | n/a | | not run |
| ACC-07 | windows | unverified | n/a | | not run |
| ACC-08 | mac | unverified | n/a | | not run |
| ACC-08 | windows | unverified | n/a | | not run |
| ACC-09 | mac | unverified | n/a | | not run |
| ACC-09 | windows | unverified | n/a | | not run |
| ACC-10 | mac | unverified | n/a | | not run |
| ACC-10 | windows | unverified | n/a | | not run |
| ACC-11 | mac | unverified | n/a | | not run |
| ACC-11 | windows | unverified | n/a | | not run |
| ACC-12 | mac | unverified | n/a | | not run |
| ACC-12 | windows | unverified | n/a | | not run |
| ACC-13 | mac | unverified | n/a | | not run |
| ACC-13 | windows | unverified | n/a | | not run |
| ACC-14 | mac | unverified | n/a | | not run |
| ACC-15 | mac | unverified | n/a | | not run |
| ACC-16 | mac | unverified | n/a | | not run |
| ACC-17 | mac | unverified | n/a | | not run |
| ACC-18 | mac | unverified | n/a | | not run |
| ACC-19 | mac | unverified | n/a | | not run |
| ACC-19 | windows | unverified | n/a | | not run |
| ACC-20 | mac | unverified | n/a | | not run |
| ACC-21 | mac | unverified | n/a | | not run |
| ACC-22 | mac | unverified | n/a | | not run |
| ACC-23 | mac | unverified | n/a | | not run |
| ACC-24 | mac | unverified | n/a | | not run |
| ACC-25 | mac | unverified | n/a | | not run |
| ACC-26 | mac | unverified | n/a | | not run |
| ACC-27 | mac | unverified | n/a | | not run |
| ACC-28 | mac | unverified | n/a | | not run |
| ACC-28 | windows | unverified | n/a | | not run |
| ACC-29 | mac | unverified | n/a | | not run |
| ACC-29 | windows | unverified | n/a | | not run |
| ACC-30 | mac | unverified | n/a | | not run |
| ACC-30 | windows | unverified | n/a | | not run |

## Run metadata

- App version: record from the installed build.
- Commit: record the exact build commit.
- Packaging mechanism: record `pyinstaller` or `pbs-uv` from `docs/phase-1-feasibility-results.md`.
- Pins: record versions and real SHA-256 values for FFmpeg, yt-dlp and Python runtime.
- Per platform: machine model, OS build, GPU/driver and run-id (`YYYYMMDD-mac` or `YYYYMMDD-win`).

## Fixtures

Record fixture ID, origin (URL or local), SHA-256, duration, resolution and extraction mode. Do not commit media, cookies, keys or evidence.

## Measured batch

Paste the Mac and Windows `acceptance batch-report` output under separate run IDs. Keep RSS summary provenance and baseline paths.

## Deviations

Record every blocked or unverified item and its reason. Do not convert an exit code into an acceptance result.

Current blockers: Task 0 packaging mechanism, verified font bytes/checksum, production model catalog and real pins remain prerequisites. Real Windows and installed-bundle media quality checks have not been performed by these unit tests. All rows remain unverified until evidence is recorded.
