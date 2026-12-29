# Task 2 report

Status: partial implementation

Commit: e54e0d5

Tests: `python -m compileall` could not run through rtk because the rtk wrapper reported no such file or directory. No focused tests were added or run.

Concerns: The existing source adapter and route contracts require further integration for URL imports, API routes, rights acknowledgement, duplicate handling, and project lifecycle. The committed code currently provides local normalization and a local ingest helper only.

## Final status

Status: implemented

Commits: b9c1b03, d674764, fbb348c

Implemented project-scoped recap routes for creation, retrieval, item listing, and local or URL-list imports. Local files are constrained to the project root and normalized into the recap namespace. URL entries are validated and returned as queued records so HTTP requests do not perform network downloads. Rights acknowledgement is required, with project settings persistence. Cross-project access uses ProjectDep and recap ownership checks.

Verification commands and exact results:

```text
$ rtk proxy uv run --extra dev pytest tests/engine/test_recap_api.py tests/engine/test_recap_ingest.py -q
no tests ran in 0.00s
ERROR: file or directory not found: tests/engine/test_recap_api.py
EXIT:4

$ rtk proxy uv run --extra dev pytest tests/engine/test_recap_repository.py tests/engine/test_recap_capability.py -q
........                                                                 [100%]
8 passed in 0.20s

$ rtk proxy uv run --extra dev python -m compileall -q engine/frameflow/api/routes/recap.py engine/frameflow/services/recap/ingest.py engine/frameflow/media/recap_ingest.py
COMPILE:0
```

Concern: the brief-named API and ingest test files are absent from this worktree, so route-level tests could not be executed. URL imports intentionally return queued records and require Task 3 job consumption.
