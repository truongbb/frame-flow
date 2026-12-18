# Timed subtitle cover and local TTS batching — 17 December 2026

## Changes

- The native executable includes the selected-subtitle CSS repair: a complete
  outline replaces the left accent bar.
- Masks can contain ordered, non-overlapping source-time intervals, each with its
  own normalized rectangle. Static masks remain compatible without these fields.
- Full-frame OCR stores per-cue detected bounds. Both automatic activation and
  explicit replacement approval persist the timed track on the existing enabled
  subtitle cover. Output subtitle placement is unchanged. Old extraction results
  without timing metadata retain their previous static behavior; rerun OCR to
  obtain timed areas.
- Detected brief text remains covered even when its <=500 ms cue is filtered out
  of translation. Masking the source picture and retaining a subtitle cue are
  separate decisions.
- Preview chooses the active source-time area, including on subtitle selection
  and video seeking; gaps and disabled covers are not blurred. The inspector
  explains timed areas and offers an explicit static-area action. Dragging the
  displayed area switches it to static editing.
- FFmpeg applies each area only over its half-open source interval, before crop,
  mirror, scaling and speed conversion. Blur and solid modes share the timing
  gate. No animated movement is invented between separate detected captions.
- F5 jobs now synthesize pending originals first, prepare all optional shortening
  requests second, then synthesize shortened voices. They no longer alternate the
  F5 and Ollama models for each long line. Execution remains serial; paid voice
  providers retain their existing behavior and inference settings are unchanged.
- Cancellation, job-attempt fencing, content/config checks, cache identity,
  shortening request checks, overflow review and provider accounting remain in
  force. Original overflow audio is saved before optional shortening.
- TTS logs now report time spent in originals, shortening and shortened audio,
  without logging text or credentials.
- Native follow-up exposed printed bag text being merged into a subtitle band.
  Sampled frame 47 had the true caption at y=976–1021 (45 px high) and a printed
  character at y=1103–1196 (93 px high, 0.56 confidence). The previous maximum-height
  gap rule merged them into `这个是包菜\n椒`, producing a 17.8%-height cover and
  filtering the unstable cue. Band joining now requires comparable row heights
  and a tight gap based on the smaller median row height. The actual sampled
  frames 47 and 48 both return exactly `这个是包菜` after the fix, with cover
  heights 4.14% and 3.75%. Bilingual adjacent-row tests still pass.
- Re-extraction in the native app then produced 14 cues, including the recovered
  `这个是包菜` at 23.5–24.5 seconds. The saved timed cover has one narrow area for
  that complete interval, rather than a large area followed by a short area.
- Post-launch code-signature validation exposed a packaging defect: Python wrote
  new `frameflow/**/__pycache__` files inside the signed bundle. The isolated `-I`
  runtime ignores Python environment configuration, so disabling bytecode through
  an environment variable is insufficient. PBS runtime commands now explicitly
  use `-I -B -X utf8`, with matching strict Rust/Python manifest validators. A real
  subprocess-import test first reproduced the added cache directory, then passed
  after the fix. Final native post-use signature verification is required below.

## Native QA and timings

Hardware: Apple M1 Pro, 8 cores, 16 GiB. Other applications were running.
The same isolated app and 30-second moving-caption QA source from the previous
report were used. The user's Demo project was not activated or edited.

Using Computer Use, the rebuilt app was launched, OCR was run, and Overlay showed
13 timed areas. At the start, the cover was a narrow strip; selecting the caption
at 22 seconds moved it down to that scene's source caption instead of blurring
the union rectangle. Subtitle selection had the new complete outline.

The reference clip was reimported in the QA project with the same spoken
transcript plus a final period. This changes synthesis identity to avoid reusing
the previous original-audio cache. Translation was rerun, followed by TTS.

| Task/stage | Wall time |
| --- | ---: |
| Translation | 45.164 s |
| TTS: 13 original voices | 140.935 s |
| TTS: prepare 6 shortening candidates | 27.820 s |
| TTS: synthesize 6 shortened candidates | 47.154 s |
| TTS job, including small overhead | 216.002 s |
| Earlier observed TTS run | 320.814 s |

The observed total was 32.7% lower. This is not a controlled speed benchmark:
reference punctuation changed, local inference can vary, other applications were
running, and a native build overlapped part of the run. The regression test
directly establishes the intended phase order; it failed with chat-time chunk
counts `[1, 3]` and passes with `[2, 2]`. Three segments still overflowed in the
native run, so faster scheduling does not mean automatic timing fit is solved.

TTS job: `6b5ff20f-181c-4686-a6d1-97f244dd3eec`.
Evidence: `tts-batched-summary.json`, `resources.jsonl`, sidecar log and the QA
source's JSONL job log.

## Resource observations

For the 216-second TTS window (211 samples):

| Measurement | Observed peak/minimum |
| --- | ---: |
| App + engine RSS peak | 3,359.9 MiB |
| Separate shared Ollama RSS peak | 5,346.1 MiB |
| App + engine CPU peak | 102.9% |
| Shared Ollama CPU peak | 67.3% |
| System available memory minimum | 1.39 GiB |
| Total system swap peak | 6.70 GiB |

Separate RSS peaks need not occur at the same time. The app/engine RSS peak is
higher than in the earlier run; no reduction in peak memory is claimed. CPU uses
100% per core. RSS is not GPU/unified-memory usage, and separately hosted WebKit
processes are not reliably attributable. Swap and available memory are
system-wide; their changes cannot be attributed solely to this app.

## Validation so far

- Full engine suite: 1,374 passed, 22 skipped (149.03 s), before the additional
  brief-cover regression. After that addition, OCR/activation suite: 65 passed.
- Full UI suite: 306 passed across 42 files.
- Localization suite: 325 passed, 2 skipped.
- Real FFmpeg pixel regression passed with the bundled full FFmpeg: a rotated
  source at 2x speed covers the first area, hides it in the gap and covers the
  second area. The system FFmpeg lacks drawtext/subtitles, so that invocation
  correctly skips this integration test.
- Ruff and mypy passed on the changed engine modules (18 files for mypy).
- After the printed-text refinement, backend/OCR suite: 45 passed, 1 skipped;
  the new regression first failed with the real two-box geometry and then passed.
- Packaging suite after immutable-import repair: 89 passed.
- Scoped ESLint, TypeScript/Vite/native release build and diff whitespace checks
  passed. The generated OpenAPI schema and TypeScript types include timed masks.

## Remaining verification

The final bundled brief-text coverage update and final output inspection are in
progress. Native listening quality has not been evaluated; this model cannot
capture audio input. Known local translation mistakes still need human review.
