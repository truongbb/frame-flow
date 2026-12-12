# M6–M8 review dispositions

All findings verified against the owned plan and referenced owner contracts. Plan-only edits; proposed tests were not run as production code does not exist.

## M6

1. **ACCEPTED — Stopped engine stale mutations.** Lifecycle/socket/resource epochs guard success, rejection, finally, dirty refetch and stop invalidation.

2. **ACCEPTED — Initial GET failures.** Inspect every settled fetch; failed authoritative sync never drains events or reports live. Auth refresh/resource missing/network recovery are explicit.

3. **ACCEPTED — Close code retry loops.** 4403/4408 terminal; 4409 allows one complete reconnect/refetch then terminal on repetition.

4. **ACCEPTED — Spend units.** Daily cap and reserved usage labelled monetary amounts; unit_price stays per billing_unit; no invented currency code.

5. **ACCEPTED — useResource dependency races.** Epoch invalidation on deps/reload/unmount/setData, guarding success/error/finally.


## M7

1. **ACCEPTED — In-flight save editing.** Synchronous saving lock blocks every mutation/shortcut, shares in-flight save promise, preserves draft on failure.

2. **ACCEPTED — Replacement extraction stash loss.** Preserve restored draft as conflicted/exportable; block save/enqueue until explicit discard. Unsupported-schema bytes quarantine/export.

3. **ACCEPTED — Moved context neighbours.** Distinct #moved:before/#moved:after synthetic keys activate both neighbourhoods.

4. **ACCEPTED — Patch semantic coalescing.** Only same-class/same-field text or timing coalescing; source/translation/review ordering remains separate.

5. **ACCEPTED — Draft target IDs after save.** ensureSaved returns {editorRevision,idMap}; guarded actions remap and validate captured targets, never send draft IDs.

6. **ACCEPTED — Unsaved ASS IDs.** Preview-only deterministic UUID5 mapping, duplicate/collision rejection, no persisted/domain validation relaxation.

7. **ACCEPTED — Equal-revision completed jobs.** Independent derivedResources/editor dependency and PreviewManifest refresh preserves dirty history and updates voice/output availability.

8. **ACCEPTED — Voice readiness.** Consume M4 check_voice_dependencies with raw/fit/config keys and ready Artifact; stale track carries no current artifact ID.

9. **ACCEPTED — RenderSpec revision mismatch.** R19 only SourceVideo expected editor revision CAS; clean action has no dummy save or spec equality.

10. **ACCEPTED — Watermark multipart kind.** Consumed contract, inspector and test require kind=watermark plus file.

11. **ACCEPTED — Editor event adapter/source filter.** M6 exports EditorEventSource/useEditorEvents; route passes adapter, M7 filters R24 source_video_id and unsubscribes on engine generation changes.

12. **ACCEPTED — Invalid Vitest shell filters.** Replaced parenthesized unquoted globs with supported separate filename arguments.


## M8

1. **ACCEPTED — Frozen package resources.** Explicit collect_data_files for db/migrations/*.sql and media/render/fonts/*; wheel/frozen inventory validation.

2. **ACCEPTED — Watchdog/Rust deadline.** EOF sweep starts by0.5s, grace3s completes before Rust5s force-kill; detached new-session POSIX child + stalled lifespan fixture.

3. **ACCEPTED — Diagnostics overlay.** Diagnostics stays outside M6 gated/inert content; nullable api/native controls work without engine.

4. **ACCEPTED — Conflicting acceptance review derivation.** Reuse M2 compute_source_review, latest chain/frontier, authoritative cancellation/reason codes.

5. **ACCEPTED — Restart state expectation.** Inspect interrupted attempt; permit automatic local retries; distinguish exhaustion/provider-unknown/manual retry and compare provider evidence.

6. **ACCEPTED — Installed CLI missing environment.** bundle_env bootstrap before settings for both mechanisms; manifest resource discovery, explicit/default app-data/models and custom desktop settings.

7. **ACCEPTED — Probe completion race.** Health probes_complete field; bounded polling before bundle smoke integrity/version assertions.

8. **ACCEPTED — Insufficient job-dump.** Explicit redacted source/job/attempt/provider/artifact/snapshot/review evidence schema uses actual M1 fields and joins.

9. **ACCEPTED — Invalid cache request.** Explicit full target IDs/current revision with identical semantic context/chunk inputs; verify successful cache hit, not422.

10. **ACCEPTED — RSS evidence overwrite.** Distinct stage summary filenames, repeatable --rss, maximum peaks and minimum free disk across stages.

11. **ACCEPTED — Dedupe intake contract.** 201 per-item duplicate outcomes and422 details.items for all-duplicate requests.

12. **ACCEPTED — Invalid Cargo filters.** Run cargo test suite rather than multiple positional filters.


## Applied owner decisions and interfaces

- R19: M7 clean render actions use expected SourceVideo editor revision only.
- R20/R26/R27: M8 restart evidence and provider request history distinguish unknown requests/manual acknowledgement from safe local retry; M7 never acknowledges automatically.
- R21/R30: M8 attempt-qualified output paths and immutable artifacts; M7 sticky user_edited_at on user content/timing/voice/segment-set operations, preserved on status-only/automatic updates.
- R23: M7 save imports frameflow.jobs.batch_status.refresh_batch_status in the same transaction whenever review derivation can change (including segment-set changes).
- R24/R29: M6 exported EditorEventSource/useEditorEvents route adapter, nullable source_video_id filtering in M7.
- R25: bundle/evidence schemas use their own explicitly named format constants; DB head must use SCHEMA_VERSION. No DB-head literals added.
- R28: M6/M7 consume M1 CSP; no new policy relaxation introduced.
- M7 ensureSaved now returns `{editorRevision:number,idMap:Record<string,string>}`; all local action consumers updated.
- M8 additive HealthResponse.probes_complete, configure_bundle_environment, redacted job_dump dict, repeatable --rss contract; root notified.
- R22 is worker/recovery-owned, no duplicated credential scrub introduced.

## Validation and limits

Static inspection and narrow searches only for plan changes. No implementation/runtime tests claimed. Actual separate Phase0 experiment did complete: mac-separation/frameflow-vi-with-background.mp4 plus WAV stems/comparison, report.json; CPU HDemucs30s inference10.370s, peak process-tree1.47GB, no audio upload; listening quality unverified. Root owns shared ledger and final listener handoff.
