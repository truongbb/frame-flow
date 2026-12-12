# M4/M5 round-1 finding dispositions — 2026-12-12

Scope: only M4 localization and M5 render/jobs/CLI plans changed. Canonical plan and M1–M3/M6–M8 are owned by other agents. This is a plan correction, not runtime implementation/test evidence.

## M4

1. ACCEPTED — `run_provider_call` checks M1 unresolved sent/outcome_unknown rows across every job/attempt with provider+request_hash immediately before sent publication, in the same transaction. Already-queued identical requests cannot resend. Acknowledgement targets prior row IDs only.
2. ACCEPTED — provider bytes/raw output use segment/raw-hash/request-ID paths, fitted output uses fit-hash/attempt-ID; shortening never overwrites the registered original.
3. ACCEPTED — Azure public-region allowlist at settings PUT and adapter build; HTTPS exact-host/port/userinfo/query/fragment checks before attaching key; no redirects. Malicious-region and redirect regressions specified.
4. ACCEPTED — full semantic request/dependency reconstruction inside promotion transaction (context, glossary, profile/budgets, model/options, active extraction and target hashes); changed dependencies stay cache-only and return waiting_review/DEPENDENCIES_STALE.
5. ACCEPTED — ordinary and shortened translation attachments stale prior VoiceArtifact rows plus source track in the same transaction; immutable Artifact files remain usable by pinned snapshots.
6. ACCEPTED — final track promotion re-reads active set/settings/raw+fit dependencies; exact signature and hash must match before pointer can become fresh. Changed editor state leaves cache-only artifact and stale pointer.
7. ACCEPTED — first-attempt resolved target/chunk checkpoint (`localization_runs`, migration0006) survives retries and includes failed chunks; completed chunk promotion rows prevent duplicate attachments/revision bumps.
8. ACCEPTED — ANY missing required cue, even outside synthesis scope/refit-only empty scope, returns waiting_review/DEPENDENCIES_STALE; no undefined track variable/artifact ID.
9. ACCEPTED — `provider_response_commit` wraps response validation/file write/normalization/success commit. Ordinary error/cancel while still sent makes outcome_unknown; if DB unavailable durable sent remains, worker/retry guard blocks resend. Known billed failures are durably failed. Cancelled job remains cancelled but unresolved ledger guard persists.
10. ACCEPTED — fixture and contract use M5 `apply_result` + exact R26 mapping; TTS_OVERFLOW attempt completed; only spend-refusal trio failed, unknown outcome_unknown. M5 parity test specified.

R decisions applied: R19 no independent RenderSpec equality; R20 global send guard/ack/exception safety; R21 immutable artifacts and checkpointed promotion reuse; R25 current SCHEMA_VERSION assertions; R26 mapping; R27 via M1 retry helper; sticky `Segment.user_edited_at` is preserved during review status changes. R23/R24/R28/R29 have no new M4-owned schema/API work.

## M5

1. ACCEPTED — snapshot CAS compares expected SourceVideo.editor_revision only. Saved RenderSpec existence/asset readiness is required; spec revision may be older.
2. ACCEPTED — `apply_result` checks all-attempt unresolved ledger rows BEFORE transition/retry; state-persistence retry never reruns the handler. Startup recovery uses all attempts too.
3. ACCEPTED — fast/balanced/quality map to actual encoder controls; libx264 veryfast/medium/slow, NVENC p3/p5/p7, VideoToolbox bitrate defaults. Both preview/final discovery probes required.
4. ACCEPTED — BEGIN IMMEDIATE covers queue selection+start; lost claim is idle/race outcome; loop infrastructure exception boundary prevents cancellation race from terminating worker.
5. ACCEPTED — `default_worker_factory(ctx)` passes db, app_data_dir and clock explicitly. Non-injected default path test added.
6. ACCEPTED — default dimensions derive from crop; named crops resolve centrally including 4:5; 1920x1080->9:16 yields centered608x1080. Custom tests set custom preset.
7. ACCEPTED — background_only requires only background; background_plus_vocals requires both; pins only consumed stems.
8. ACCEPTED — destructive credential cleanup runs only via RECOVERY_HOOKS after exclusive worker lock; explicit lock-refusal no-scrub test.
9. ACCEPTED — compose subtitles/masks/watermarks at FINAL geometry; PreviewScaleStep downscales completed frame before speed. RenderPlan stores encoded dims separately, JASSUB uses final play_res.
10. ACCEPTED — both fresh/reused render completion require snapshot JSON artifact; reuse repairs post-video-registration crash. Missing registered outputs regenerate to new attempt-qualified directory, never overwrite old registered path.
11. ACCEPTED — R26 mapping centralized and M4 fixture parity required.

R decisions applied: R19–R29 as relevant. R23 exports refresh_batch_status from frameflow.jobs.batch_status for editor transaction use; R24 source ID in worker events; R25 indirectly through M1 current schema; R26 exact outcome mapping; R27 retry pointer; R28/R29 no M5 ownership. R30 default-worker factory matches canonical.

## Cross-owner coordination sent

- M1: acknowledged_at + list_unresolved_provider_requests optional job_attempt_id/job_id/provider/request_hash, acknowledge_provider_requests row IDs; quality enum fast/balanced/quality.
- Root: localization recovery checkpoint tables are not a second job input mechanism; jobs.input_json/input_snapshot_hash immutable enqueue input remains R3 authority.
- M7/M8 owner: final-resolution ASS geometry, check_voice_dependencies only readiness source, attempt-number output paths, sticky edit provenance.

## Validation performed

- Read each original numbered finding and traced actual owning snippets in M1, M3, M4, M5 and canonical R19–R29.
- Static searches for old apply_outcome name, fixed raw/fitted paths, RenderSpec equality, default JobWorker(ctx), fixed output paths and obsolete schema literal.
- Added implementation-level regressions in owning task sections. No production tests were run because no engine/application implementation exists in this workspace.
