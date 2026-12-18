# FrameFlow — Phase 2 backlog

Phase 2 adds remote intake and administration without changing the phase-1 media model. The local engine remains the reference implementation; the VPS version reuses its typed pipeline behind an API.

## Epic P2-1: VPS control plane

- FastAPI service with authentication and device/user management.
- PostgreSQL schema for projects, jobs, artifacts, review decisions and publishing profiles.
- Persistent queue and worker leases; choose PostgreSQL-only or Redis after measuring phase-2 load.
- Object storage with lifecycle retention for source, proxy and output files.
- Docker deployment, migrations, backups, health checks and resource limits so Kronos and Hearth are not starved.

## Epic P2-2: Remote intake

- Responsive admin UI for pasting Bilibili/Douyin URLs from phone or desktop.
- Batch creation, source inspection, duplicate detection and job status.
- Download and process videos on the VPS independently of desktop availability. Keep originals and intermediates temporarily with explicit storage limits and retention.

## Epic P2-3: VPS processing

- Run the phase-1 Python media engine in a server worker process, independent of the desktop shell.
- CPU render with FFmpeg; benchmark the shared 4-vCPU/8-GB VPS before committing to throughput.
- Use external ASR/TTS APIs when local inference exceeds the VPS resource budget.
- Claim/renew/complete jobs with artifact hashes and recovery after restart.
- Desktop machines are independent phase-1 applications, not required always-on workers. Additional remote workers are outside the initial phase-2 scope.

## Epic P2-4: Remote editor and review

- Browser editor for subtitle text/timing, watermark and blur regions.
- Proxy video preview and WebSocket progress.
- Time-based subtitle regions: allow multiple subtitle boxes, each with start/end times, because burned-in source subtitles may move during a video. Coordinate OCR sampling, masks and output placement against those intervals. Deferred from the 14 December 2026 usability feedback at the user's request.
- Approve, reject, regenerate voice and render-again actions.
- Telegram notifications and signed callback buttons; web remains the source of truth.

## Epic P2-5: Publishing

- Facebook Page publishing through the supported API and permissions.
- TikTok publishing through the supported API/reviewed app flow.
- Publishing profiles, captions, hashtags, schedules and idempotency keys.
- Manual approval, automatic publish and conditional publish settings.

## Epic P2-6: Automation

- Scheduled channel checks for configured sources.
- New-video dedupe and template application.
- Retry policy per stage, dead-letter jobs and alerting.
- Implement scheduling and workflow orchestration in the application code. No n8n dependency.

## Epic P2-7: Operations and safety

- Audit log, encrypted provider credentials, rate limits and per-device quotas.
- Storage cleanup, backup restore drills and observability.
- Rights/attribution metadata and a review gate for content whose rights are unknown.

## Deferred: AI operation modes and MCP (16 December 2026)

User decision: improve and verify the existing engine first. AI orchestration does
not repair poor OCR, subtitle timing, translation, voice fitting or rendering.
Neither AI mode nor an MCP server is part of the current repair work.

- AI orchestration: expose the existing typed pipeline as tools, optionally through
  an MCP server, so an assistant can inspect sources, extract subtitles, translate,
  generate voice from a reference, review results and request rendering.
- AI processing: evaluate model/API services for subtitle reading/OCR, translation
  and reference-voice generation, with the engine owning timeline validation,
  artifact handling and final video rendering. Compare quality, latency and cost
  against the verified local pipeline before choosing providers.
- Offer Manual and AI-assisted operation separately from Local, API and mixed
  execution. An AI-assisted run may still use local OCR or TTS.
- Add provider settings for base URL, API key, model, connection checks and sign-in
  where supported; keep reference audio and transcript with voice settings.
- Define review checkpoints, cancellation, resumability, spending limits and
  credential handling before enabling autonomous processing.
- Entry gate: demonstrate reliable OCR across moving subtitle regions, stable cue
  timing, usable editing/review, voice fitting and complete renders on real videos.

## Phase-2 exit criteria

With both desktop machines off, the user can paste a URL from an iPad, have the VPS process it, review the proxy and subtitle result, approve or reject it through web or Telegram, and publish it to a configured Facebook Page or TikTok account with a recoverable audit trail. API publishing remains subject to supported platform capabilities and account/app permissions.
