# M1–M3 verified finding dispositions — 2026-12-12

Scope: documentation only; owned M1 foundation, M2 sources and M3 extraction plans. Each supplied finding was checked against its cited current behavior before editing. No production implementation/tests were run. All 26 findings accepted; none rebutted. Cross-owner contracts sent to root, M4/M5 and M6/M7/M8 owners.

## M1 (m1.clean)

1. **ACCEPTED / R19** — `attach_segment_result` leaves RenderSpec unchanged and explicitly defines its revision as the last spec save, not current editor revision. Shared upsert comment corrected. Render CAS is only against expected SourceVideo.editor_revision. M5 owner confirmed removing its equality check.
2. **ACCEPTED / R20** — retry_job scans unacknowledged sent/outcome_unknown requests across all historical JobAttempts, including cancelled jobs and Job.error_code=None. Acknowledgement timestamps and queuing share one transaction. Added nullable acknowledged_at to ProviderRequest and migration0003; exported filtered lookup plus acknowledgement helpers. Task7 SQL implementation avoids depending on Task8 helpers prematurely. Tests cover older attempts, cancellation and still-sent requests.
3. **ACCEPTED / R24** — nullable source_video_id added to JobEventDraft (therefore JobEvent), creation/transition/progress payload requirement and fixture example. Tests cover source/global jobs and websocket/OpenAPI payload.
4. **ACCEPTED / R27** — every running exit clears active_attempt_id; retry additionally clears it with finished_at/errors in its queuing transaction for failed/cancelled/waiting_review. New pointer appears only in start_attempt. Tests parameterized over all retryable states.
5. **ACCEPTED / R28** — img-src adds blob while keeping asset protocol; conditional ticket-stream fallback adds only loopback sidecar media origin. Real WebView checks required for blob previews and fallback audio/video seek.
6. **ACCEPTED / R25** — fresh/head/upgrade/idempotence/health/readiness compare SCHEMA_VERSION, while explicit historical target=3 tests retain version3 assertions. Static Rust parser fixture uses a literal sample payload only; it does not assert current DB head.

Additional M1 consistency: ordinary STARTUP_HOOKS prose now describes non-destructive setup, destructive scrub/recovery/reconciliation only under M5 worker lock; HealthResponse allows M8 additive probes_complete=False; OutputSettings quality enum fast|balanced|quality matches M5 mapping.

## M2 (m2.clean)

1. **ACCEPTED / R22** — destructive credential scrub moved to RECOVERY_HOOKS, before interrupted-download recovery under worker ownership. Removed per-job global scrub, corrected executable hook registration, shared summaries and focus references. Test second CLI beside desktop must preserve live cookie file before lock rejection.
2. **ACCEPTED** — subprocess supervision persists through pipe draining with <=100ms cancel/deadline checks, one-second EOF grace and bounded cleanup. POSIX process-group / Windows nested Job Object ownership survives leader exit; Windows suspended assign-then-resume avoids child-escape race. No unconditional reader join or reliance on dead-parent psutil traversal. Tests child-exits/grandchild-inherits-pipes plus cancellation/deadline during drain.
3. **ACCEPTED / R21** — immutable sources/<source-id>/generations/<attempt-id>/original.ext|thumbnail.jpg|proxy.mp4 paths. Reuse requires ready file existence/hash, proxy config pins source identity and selected streams. Missing/stale regenerates a new path/row and advances pointers atomically, never reuses UNIQUE registered paths. Added recovery and crash-after-promotion tests.
4. **ACCEPTED** — credential_store_lock combines threading and portalocker process lock across keystore first get-or-create, encrypt/publish and DB commit; import/delete and decrypt snapshots share it. Both platform imports retain the same surviving key. No keychain/file I/O inside write tx.
5. **ACCEPTED** — tool-operation cross-process lock plus BEGIN IMMEDIATE dedup query and enqueue in one transaction. Rollback holds operation lock across select/hash/smoke/activation and rechecks queued update/CAS in activation transaction. Baseline/update activation use same lock order. Concurrent enqueue and rollback tests added.
6. **ACCEPTED** — every nonempty cookie value registered, including lengths1–5; no length exemption. Tests echo short secrets outside recognizable header syntax.
7. **ACCEPTED** — proxy_argv requires video_stream_index and nullable audio_stream_index, maps absolute 0:<index>; handler passes probe.video.index and selected audio absolute index. Attached-cover-first fixture required.
8. **ACCEPTED** — SourceServices dataclass and complete fixture created in Task7; Task8 extends module with factories/hooks. Task7 tests no longer depend on a future constructor.

## M3 (m3.clean)

1. **ACCEPTED** — enqueue_extraction uses preallocated extraction ID, creates Job first, then FK-linked Extraction and input in the same transaction.
2. **ACCEPTED / R21** — saved promotion_outcome + semantic hash on extraction metadata, checked before set-running and in promotion tx. Committed result reused without new segment IDs/inserts/activation. Waiting-review retry and crash-after-promotion tests. Actual re-extraction creates new Job+Extraction.
3. **ACCEPTED** — migration0005 and Segment model gain sticky user_edited_at, backfill edited/approved/deleted; protection query includes provenance irrespective of needs_review/status overrides. M7 owner informed to set on manual create/text/time/voice/delete; M4 preserves it. Regression covers overflow and explicit override.
4. **ACCEPTED** — model preparation outside tx, immutable generation output; activate_model_install does SQL pointer upsert immediately behind check_attempt_fence. Cancelled attempt cannot change current model. Test cancellation after checksum before activation.
5. **ACCEPTED** — model_activations DB pointer selects complete immutable generation; old generation never moved/deleted during install. Crash before commit retains old pointer; after commit resolves new complete generation. Worker-owned staging cleanup cannot delete pinned generations. ModelRegistry gains db keyword. Root and M8 owner informed.
6. **ACCEPTED** — SeparateJobInput includes source_hash/source artifact and resolved stream/model fields; first-attempt SeparateInputEnvelope freezes source after pre-download chain creation. Original Job/Attempt scheduling hashes remain immutable; resolved_input_hash separately identifies complete semantics and producer cache. Source/hash checked at promotion. Retry reuses envelope.
7. **ACCEPTED** — ExtractJobInput moved into earlier inputs.py, pins source and actual ASR artifact, kind/stream/offset, plus PinnedModel generation/version/manifest and weight hashes. No lookup of current vocals or defaults on retry. Deferred first resolution persisted once under original scheduling fence; producer hash uses resolved_input_hash. Missing pins fail explicitly.
8. **ACCEPTED** — manual separate route defers model prerequisite until handler probes; auto-detected/explicit BGM completes without model. POST {} + BGM/no-installed-model regression added.
9. **ACCEPTED** — AudioStreamInfo adds signed source_start_ms relative to displayed video zero; extract_wav single filter pads positive offset, trims negative pre-roll and normalizes to source duration. ASR uses aligned source WAV or already-aligned vocals; no extra cue shift. Separation stems use full source timeline/sample count. Offset fixture required.
10. **ACCEPTED** — runtime ExtractJobInput/ResolvedExtractInput defined in Task5 inputs.py before ModeEnv fixtures/tests; service reexports in Task8, no TYPE_CHECKING-only constructor.
11. **ACCEPTED / R25** — current-head extraction migration test compares SCHEMA_VERSION only; historical5 test explicitly migrates target=5.
12. **ACCEPTED** — config-create test now uses downloaded_source_without_config then aliases it locally for existing assertions; second request tests revision conflict.

## R-decisions / integration

- R19, R20, R21, R22, R24, R25, R27 and R28 applied directly. R23 batch derivation remains M5/M7-owned; M1/M3 keep their transaction-level revision bumps and worker refreshes after outcome. R26 corrected M3 apply_outcome_as_worker mapping. R29 adapter is M6/M7-owned and JobEvent now supports its filtering.
- Applied root-approved R30 refinements: sticky edit provenance, immutable model generations with SQL activation, source-aligned audio, deferred scheduling hash separate from resolved semantic hash, exact source generation paths.
- M1 provider lookup signature: list_unresolved_provider_requests(conn, *, job_attempt_id=None, job_id=None, request_hash=None, provider=None); filters AND, status sent/outcome_unknown, acknowledged_at IS NULL. acknowledge_provider_requests(tx, request_ids) sets timestamp without cost release.
- M2 proxy_argv(ffmpeg, src, dest, *, video_stream_index, audio_stream_index).
- M3 ModelRegistry(models_dir, catalog, *, db), pin/require_pinned; model_activations in migration0005.
- M3 prepare_extract_input outside transaction; enqueue_extraction additionally accepts prepared_input; resolved input envelope durably pins media/model identity.
- No runtime success inferred from plan changes; independent round2 review requested by parent remains pending.
