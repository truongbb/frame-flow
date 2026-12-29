# Task 3 report

Round 4 implemented and verified the checkpointed recap worker behavior in this worktree.

## Source changes

- `engine/frameflow/jobs/recap_worker.py`
  - Creates a durable attempt row before invoking a handler, with monotonic attempt numbers and stable `job-id-attempt` IDs.
  - Checks cancellation before handler execution and gives cancellation precedence over a late handler result.
  - Rechecks item or project revision immediately before publish, preventing stale output registration.
  - Executes the handler publish callback inside the committing transaction.
  - Records `UnknownProviderOutcome` as `needs_review` without an automatic retry.
- `engine/frameflow/services/recap/jobs.py`
  - Enqueued jobs now capture the exact input revision. Assemble jobs no longer add a synthetic revision offset.
- `tests/engine/test_recap_worker.py`
  - Replaced skeletal tests with ten SQLite-backed behavioral tests using deterministic fake handlers.

`JobWorker` and the existing `Job` enum/table were not modified.

## Required tests

- `test_worker_publishes_import_and_updates_item`
- `test_worker_records_new_attempt_on_retry`
- `test_resume_reuses_committed_checkpoint`
- `test_cancel_during_handler_wins_and_registers_nothing`
- `test_stale_item_revision_cannot_publish`
- `test_stale_project_revision_cannot_publish`
- `test_unknown_provider_result_needs_review_without_retry`
- `test_disabled_enqueue_rejected`
- `test_local_import_does_not_hold_database_writer`
- `test_runtime_start_stop_joins_worker`

## Commands and output

```text
$ rtk .venv/bin/python -m pytest tests/engine/test_recap_worker.py -q
..........                                                               [100%]
10 passed in 0.73s

$ rtk .venv/bin/python -m pytest tests/engine/test_recap_worker.py tests/engine/test_recap_jobs.py tests/engine/test_recap_api.py tests/engine/test_recap_ingest.py tests/engine/test_worker.py -q
....................................................................     [100%]
68 passed in 11.66s
```

## Round 4 escalation

Added cancellation precedence for unknown provider outcomes, recap/project ownership checks for resume, committed-checkpoint reuse in import handlers, cancellation-aware subprocess context, and runtime worker stop cleanup. Expanded the worker suite with deterministic local-import media fakes, subprocess cancellation, serial claims, cancel races, duplicate-publish restart protection, stale revision edits, and cross-recap resume rejection.

```text
$ rtk .venv/bin/python -m pytest tests/engine/test_recap_worker.py tests/engine/test_recap_jobs.py tests/engine/test_recap_api.py tests/engine/test_recap_ingest.py tests/engine/test_worker.py -q
........................................................................ [ 93%]
.....                                                                    [100%]
77 passed in 20.23s
```

## Final escalation verification

Added recovery fencing and route-level resume ownership/revision checks. The runtime now acquires an exclusive recap lease, marks interrupted attempts before starting, joins the worker on shutdown, and clears the context worker. Ruff formatting and lint pass for all changed Task 3 Python files.

```text
$ rtk .venv/bin/ruff check engine/frameflow/jobs/recap_*.py engine/frameflow/services/recap/jobs.py engine/frameflow/api/routes/recap_jobs.py tests/engine/test_recap_worker.py --output-format concise
All checks passed!

$ rtk .venv/bin/python -m pytest tests/engine/test_recap_worker.py tests/engine/test_recap_jobs.py tests/engine/test_recap_api.py tests/engine/test_recap_ingest.py tests/engine/test_worker.py -q
........................................................................ [ 91%]
.......                                                                  [100%]
79 passed in 10.78s
```

## Final assemble/resume correction

Assembly enqueue now captures the current project revision without a synthetic offset. The worker accounts for the enqueue revision bump when fencing project-level assemble work. Fresh assembly completion, missing or dangling checkpoint, invalid resume stage, and route-level resume checks are covered. Resume requires a ready committed checkpoint artifact and a resumable non-assemble stage.

```text
$ rtk .venv/bin/python -m pytest tests/engine/test_recap_worker.py tests/engine/test_recap_jobs.py tests/engine/test_recap_api.py tests/engine/test_recap_ingest.py tests/engine/test_worker.py -q
........................................................................ [ 86%]
...........                                                              [100%]
83 passed in 9.42s

$ rtk .venv/bin/ruff check engine/frameflow/jobs/recap_worker.py engine/frameflow/services/recap/jobs.py tests/engine/test_recap_worker.py --output-format concise
All checks passed!
```
