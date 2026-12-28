### Task 9 report

Implemented recap deletion and rollout hardening.

- Manifest-only recap and item deletion journals files under `recap/<recap_id>/` and rejects uncontained or directory manifest entries.
- Project deletion cascades recap rows and manifests while preserving classic source artifact pinning.
- Running recap jobs and running attempts block recap, item, and project deletion. Project-level assembly jobs block item deletion.
- Cleanup recovers abandoned RecapWorker temporary directories only while holding the recap worker lease.
- Feature-off mode rejects new recap processing and leaves queued jobs untouched. Cancel/pause remains available for existing jobs, and interrupted running jobs are retired during disabled startup so workspace deletion can proceed.

Focused verification

`pytest tests/engine/test_recap_deletion.py tests/engine/test_recap_compatibility.py tests/engine/test_workspace_deletion.py tests/engine/test_recap_api.py tests/engine/test_recap_worker.py tests/engine/test_recap_jobs.py -q` passed 51 tests before later cleanup regressions.

`pytest tests/engine/test_workspace_deletion.py tests/engine/test_recap_deletion.py -q` passed 21 tests after cleanup hardening.

`pytest tests/engine/test_workspace_deletion.py tests/engine/test_source_references.py tests/engine/test_sources.py tests/engine/test_api_setup.py -q` passed 155 tests.
