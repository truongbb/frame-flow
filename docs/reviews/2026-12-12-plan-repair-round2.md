# FrameFlow implementation-plan repairs and independent round 2

Status: **PASS for the bounded static plan review after repairs**. No actionable P1/P2 remains from the original findings or the five additional P2 issues raised during round 2. This is not runtime/application acceptance; Phase 0 feasibility gates still control backend selection and implementation readiness.

## Scope and provenance

Reviewed and repaired the canonical `2026-12-11-phase-1-full-implementation.md` plus M1–M8 under `docs/superpowers/plans/`. The user authorized Codex to take over after Claude Desktop reached quota and requested independent subagent review round 2.

Claude session `05f37ada-67e4-4b43-8c51-7cdd6f210942` left nine `.clean` reports and instructions in its temporary scratchpad; R19–R29 were present only in the canonical plan. Original findings are now preserved in [2026-12-12-round1-findings](2026-12-12-round1-findings/). Pre-edit snapshots, unified diffs and exact final plan SHA-256 identities are under `work/plan-review-fixes-2026-12-12/`; this workspace is not currently a Git repository.

| Original report | Findings | Author disposition | Independent round-2 verification |
|---|---:|---|---|
| Canonical | 5 | Accepted and repaired | Resolved |
| M1 foundation | 6 | Accepted and repaired | Resolved |
| M2 sources | 8 | Accepted and repaired | Resolved |
| M3 extraction | 12 | Accepted and repaired | Resolved |
| M4 localization | 10 | Accepted and repaired | Resolved |
| M5 render/jobs/CLI | 11 | Accepted and repaired | Resolved |
| M6 app shell | 5 | Accepted and repaired | Resolved |
| M7 editor | 12 | Accepted and repaired | Resolved |
| M8 packaging/acceptance | 12 | Accepted and repaired | Resolved |
| **Total** | **81** | **81 repaired, no rebuttals** | **81 resolved** |

Per-finding author dispositions: [canonical](2026-12-12-dispositions/canon-disposition.md), [M1–M3](2026-12-12-dispositions/m1-m3-disposition.md), [M4–M5](2026-12-12-dispositions/m4-m5-disposition.md), [M6–M8](2026-12-12-dispositions/m6-m8-disposition.md). These capture the initial repair pass; the follow-up fixes below are part of the final reviewed state.

## Independent review and follow-up

Three fresh read-only agents reviewed different authors' changes. They checked the original findings and relevant owner/consumer contracts; none edited files or claimed runtime verification. The first round-2 pass found five additional P2 issues. The coordinator repaired them and the same reviewers performed narrow rechecks:

| Reviewer scope | Additional P2 | Repair | Narrow recheck |
|---|---|---|---|
| M1–M3 | OCR still mapped attached cover art via `0:v:0` | Map the probed absolute video index; attached-cover-first regression fixture | PASS |
| M6–M8 | M6 `ApiLike` was passed to M7/M8 consumers requiring full `ApiClient` | Use the shared `ApiLike` throughout editor/diagnostics with compile-boundary coverage | PASS |
| M6–M8 | Restart evidence hashed an obsolete fixed source path | Resolve `source_path`, pin artifact ID/path/hash, rehash the same file after restart | PASS |
| M4–M5 + canonical | Frozen translation retry could use a newly selected provider/config | Freeze nonsecret config/profile, build that adapter, validate dependencies before sent publication; mismatch is not_sent/stale | PASS |
| M4–M5 + canonical | Cancel between claim commit and token publication could be lost | Publish token under lock, reread durable job/attempt, pre-handler cancellation check and barrier regressions | PASS |

Two nonblocking snippet issues were also repaired: the model-corruption test now resolves the active generation through `require_installed`, and an inline comment no longer swallows the editor `fieldErrors` declaration.

Final reviewer responses:

- `round2_foundation_sources`: **PASS** — selected-stream OCR and generation-path test fixes verified; no residual actionable P1/P2 in these changes.
- `round2_ui_packaging`: **PASS** — shared API type, pinned restart evidence and restored field verified; no actionable P1/P2 regression found.
- `round2_localization_render`: **PASS** — frozen provider pre-send gate and claim-to-token handoff verified; no residual P1/P2 in those repaired points.

## Resulting contracts

- R19–R29 are applied in their owning milestone snippets and canonical body, not only in overriding notes. R30 records the additional cross-plan decisions.
- Retry guards inspect unresolved provider requests across attempts and matching semantic requests across jobs. Cancelled jobs remain cancelled; unresolved sent rows still prevent an unacknowledged resend. Response-to-commit errors cannot cause automatic paid re-execution.
- Source/proxy/render files use immutable attempt-qualified generations. Extraction/localization completed-result checkpoints prevent duplicate promotion after a crash.
- Model installation activates immutable generations through a fenced DB pointer. Frozen extraction inputs pin actual media/model identities; scheduling-envelope hashes remain immutable.
- Sticky user-edit provenance survives automatic review flags. Editor review changes refresh batch counters/status in the same transaction. Events include source identity; M6 supplies the event adapter to M7.
- Preview composition uses final-resolution geometry before downscaling. Packaging probes wait for completed cached checks; shutdown and acceptance evidence use the corrected owner contracts.

## Validation and remaining work

All nine final plans have balanced Markdown code fences. Exact file identities and pre/post diffs are recorded in `work/plan-review-fixes-2026-12-12/final-plan-audit.json` and `diffs/`. Implementation-level regression requirements were added to the relevant plan tasks. No production test suite was run: this workspace currently contains plans and disposable feasibility probes, not the production engine/app.

Phase 0 remains partly unverified: full-length pipeline, automatic translation-provider selection and budget, labelled OCR/ASR quality, source access coverage, Windows ML execution, clean-target packaging and ten-video acceptance. The local reference-voice demo is user-accepted; local background separation and independent Python 3.12 F5 inference have separate evidence in `docs/phase-1-feasibility-results.md`. Their success does not pass the unrun gates.

Next handoff: use the repaired M1–M8 plans together with canonical R1–R30 and this review. Resolve the applicable Phase 0 gates before pinning production backends or claiming release readiness. Phase 2 remains backlog-only.
