# Canonical review dispositions

Scope: five findings in `canon.clean`, plus the cross-milestone effects of M1–M8 repairs. Original findings are preserved in `docs/reviews/2026-12-12-round1-findings/`.

1. ACCEPTED — promoted extraction replay: R21/R30 and the job state-machine recovery paragraph require durable reuse before promotion. M3 owns the completed-result fast path; M4 execution checkpoints and M5 ready-output reuse follow the same rule. Missing/stale artifacts use a fresh immutable generation, not a registered path.
2. ACCEPTED — RenderSpec/editor revision mismatch: R19 removes the equality gate; RenderSpec.revision remains the last save that wrote the spec. M5/M7 snapshot and preview checks compare expected editor revision only. No forced editor save after extraction/translation.
3. ACCEPTED — live cookie scrub: source-credential body and R22 now require the exclusive worker lock. No unconditional per-job sweep or scrub in normal STARTUP_HOOKS. Per-invocation cleanup only removes the invocation's own file.
4. ACCEPTED — stale batch counts after approval: R7/R23 now name M5's transactional `frameflow.jobs.batch_status.refresh_batch_status`. Editor review-changing saves refresh counts/status as well as revision; job outcomes call the same operation.
5. ACCEPTED — CLI constructor: R30 specifies `default_worker_factory(ctx)` constructing `JobWorker(ctx.db, app_data_dir=ctx.settings.app_data_dir, clock=ctx.clock)`. M5 owns the concrete definition and default-path test.

Additional integration: actual ProviderRequest acknowledged_at and JobEvent.source_video_id fields are in the canonical body, not only override notes. Cancellation cannot resurrect a cancelled job; durable sent rows remain unresolved if DB failure prevents classification. Added sticky user-edit provenance, model activation generations, semantic resolved-input checkpoint rules and immutable source/render generation paths to match the plan-owner repairs. No production implementation or paid API was executed by this plan repair.

Validation: independent round-2 review pending; no claim of runtime implementation correctness.
