# SQLite connection lifecycle — 18/12/2026

## Cause

The failed 67-cue TTS job stopped after reporting 57/67 cues because spawning
FFmpeg failed with `OSError: [Errno 24] Too many open files`. The later Setup
error, diagnostic ID `b22ab9bf-8f56-48e1-a019-2dd523505a40`, failed while
opening SQLite with `sqlite3.OperationalError: unable to open database file`.

`Database.connection()` cached a connection per thread and also retained all
connections in an application-lifetime list. FastAPI/AnyIO retires idle worker
threads, so replacement threads accumulated new connections while retired
threads' DB/WAL handles remained open. This is a lifecycle leak, not a need to
keep every generated audio file open. The app's database module matched the
source inspected during diagnosis.

The affected sidecar had about 247 numeric file descriptors, with its highest
descriptor at 255. There were 121 handles to `frameflow.db` and 119 to its WAL.
The earlier count of 491 was all `lsof` rows, including mapped library entries;
it was not the count of file descriptors. macOS launchd reported a default
soft maxfiles limit of 256. No process limit was changed during diagnosis.

## Change

Track each connection's owning `Thread` object. Before returning a cached
connection or opening a new one, close and remove connections whose owners
have exited. Pruning occurs before the next open so it can release resources
even near the descriptor limit. The registry is protected by the existing
lock. Connections belonging to live threads retain their per-thread isolation
and active transactions. Failed SQLite initialization also closes the partial
connection before propagating the error.

Cleanup is lazy, on the next DB access; it does not require a background thread
or a request teardown hook. No schema, subtitle, reference, audio, or project
data changes are part of this fix. The separate audio quality/reference issue
is outside this fix's validation.

## Validation

- Regression failed before the fix because completed request threads' SQLite
  handles remained usable. After the fix, those handles are explicitly closed.
- Added coverage for a live worker transaction surviving cleanup and for an
  initialization failure closing its handle before a successful retry.
- 84 focused DB/migration/worker/setup tests passed.
- Entire engine suite: 1,386 passed, 22 skipped.
- Packaging suite: 89 passed.
- Ruff passed for engine and changed tests; mypy passed for the database module.
- Scoped review of lifecycle/concurrency and requested behavior found no issues.
- A separate temporary-database stress harness ran 300 retired worker threads
  with a 256-FD limit using the delivered bundle's Python and database module.
  It stayed at 8 FDs at 1, 40, 100, and 300 retired threads; final cleanup left
  one main-thread connection and 7 FDs. SQLite retains one shared-memory handle
  after the second connection opens. Before the fix, 40 retired threads alone
  added 80 FDs, and garbage collection did not release them.

## App artifact

The fixed app is staged at
`/Users/buibatruong/.codex/artifacts/frameflow/2026-12-18-sqlite-fd-fix/FrameFlow.app`.
It is a copy of the existing `2026-12-18-full-67-qa` app with the tested database
module replaced, stale bytecode removed, the wheel RECORD updated, and the app
signed again. The original app bundle is preserved.

The artifact directory also contains `stress_connections.py`,
`stress-result.json`, and `verify_app.py`. Bundle verification uses an isolated
sidecar and temporary app data; it does not regenerate the user's video.
