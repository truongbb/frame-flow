# OCR and editor repair — 16 December 2026

## Scope and decisions

Improve the existing engine and fix the reported editor interactions before adding
AI operation modes. AI/MCP ideas are recorded in `phase-2-backlog.md` and deferred.
Preserve Chinese-only source captions for translation; remove Han fragments and
parallel Chinese rows from captions containing a Latin sentence.

## Implemented

- RapidOCR detects caption bands on the full display frame for every sample. The
  original subtitle rectangle supplies a scoring hint rather than a hard crop.
  Spatial row ordering, temporal representative selection, numeric/negation guards
  and conservative jitter grouping remain in place.
- Production OCR removes cues lasting at most 500 ms, rejects symbol-only readings
  and joins matching captions around brief noise without crossing a blank frame.
- Subtitle review supports approve all, per-row approve/delete/timing edits and a
  repeat merge preserving the complete display interval with one copy of the text.
  The list stays visible while the selected-line inspector scrolls independently.
- Review Voice opens the editor without retrying a paused TTS job. Unknown provider
  outcomes retain their explicit acknowledgement flow.
- Voice playback requests the media artifact ID, not the voice database row ID.
  Audio loading/playback errors are visible. Overflow audio can be auditioned while
  remaining failed and render-blocking; failed lines offer targeted regeneration.
- Per-line translation/regeneration labels explain their scope. Voice enabled and
  source/output comparison have explanatory text. Redundant outer play/pause was
  removed; native video controls remain.

## Native QA findings and follow-up fixes

The rebuilt native app was opened with Computer Use. Navigating Demo → Batch 1 →
Review Voice opened the editor without creating another TTS attempt. A full new OCR
was started from Subtitle extraction, then monitored from Logs.

Two additional defects were found during this pass:

1. Interactive row controls inside listbox options were flattened in the macOS
   accessibility tree. Subtitle rows now use grid/row/cell semantics and keyboard
   selection scrolls to the selected row.
2. Leaving and reopening Subtitle extraction lost the locally remembered job ID,
   hiding progress and completion review. The screen now reattaches to the active
   extraction and uses the shared progress/timer component.

## Real OCR measurement

Hardware: Apple M1 Pro, 8 CPU cores, 16 GiB RAM. Other applications were running.
The measured app is isolated at
`/Users/buibatruong/.codex/artifacts/frameflow/2026-12-16-ocr-ui-qa/FrameFlow.app`.
The original app bundle was not overwritten; it was closed with no running jobs.

Native extraction job `bc4bd2be-9af5-41f1-ab52-74a524d3fde8` processed the full
230.271-second source in **112.06 seconds**, producing **68 cues**, including eight
flagged for OCR jitter and **zero cues lasting at most 500 ms**. The result is pending
replacement review, so the user's existing edited subtitles are preserved.

| Measurement | Value |
| --- | ---: |
| App + engine process RSS peak | 585.5 MiB |
| App + engine process RSS mean | 430.5 MiB |
| Process CPU peak | 550.8% |
| Process CPU mean | 366.6% |

CPU percentages use one core = 100%. RSS is the sum of observed native/engine
processes and their descendants, not total system memory or GPU allocation;
separately hosted WebKit processes are not reliably attributable. The machine had
about 3.4 GiB available memory and 3.5 GiB existing swap use during startup; neither
should be attributed solely to FrameFlow. Small UI regression tests overlapped the
later part of the OCR run, so this is an observed working-session measurement,
not an isolated benchmark.

The shifted-caption failure is directly improved: the old fixed crop returned
blank around 162 seconds; full-frame OCR returned `来喂小鸡了` from 162–163.5 s,
`这个是包菜` from 163.5–164.5 s and
`我奶奶提前把包菜都给切好装起来了` from 164.5–168 s. Five existing frame images
were also compared directly using the bundled RapidOCR runtime.

Evidence: `ocr-native-summary.json`, `ocr-native-result.json` and `resources.jsonl`
under the isolated artifact directory. Native startup, editor use, complete
translation/TTS/render checks and final packaging results are recorded below as
they are verified. A successful OCR run does not establish general OCR accuracy.

## Final native pass — 17 December

Additional defects reproduced and repaired with regression tests:

- Undo back to a clean editor no longer leaves a stale recovery draft to restore
  on navigation. Terminal jobs refresh voice/review data even when the editor
  revision is unchanged, without overwriting unsaved edits.
- Splitting, merging and deleting retain a useful selected line rather than
  unexpectedly jumping to the first line.
- Rendered playback uses volume 1: the file already contains the audio mix.
  Previously original-volume 0 also muted the generated speech during playback.
  Native playback now shows volume 1 with original-volume 0, and Play/Pause works.
- OCR records detected subtitle bounds. Activating the result expands the existing
  enabled subtitle cover to include those bounds, keeping the output subtitle
  position unchanged. Disabled covers remain disabled.

The last bundled OCR job `65cbe38b-f4f4-4bee-9a8d-ef6d423d4598` processed the
30-second excerpt in **14.669 s** and produced 13 cues. It correctly waited for
replacement approval. Approval was exercised only in the isolated QA project.
The detected vertical bounds were 0.56172–0.80156, versus the initial cover at
0.61704–0.69390. Native editor display and the saved render spec confirmed cover
expansion, with the Vietnamese subtitle rectangle unchanged. The user's Demo
project remains on its existing edited subtitles with the earlier OCR pending.

| Native task on the 30-second excerpt | Wall time | Outcome |
| --- | ---: | --- |
| Initial OCR | 15.196 s | 13 cues |
| Translation | 46.143 s | Completed |
| Initial TTS | 320.814 s | Review required: 3 overflowing segments |
| Regenerate one shortened, merged line | 12.664 s | Completed |
| Preview render | 3.759 s | Completed |
| Full output render | 3.601 s | Completed |

Full render job `c5d865f4-5583-4694-8b50-01282fc4e8bf` produced video, SRT, VTT
and a manifest. The manifest identifies **h264_videotoolbox**, FFmpeg 9.1.
This confirms the selected hardware encoder, not that every filter or decode step
uses the GPU. This output predates approval of the final OCR bounds; it demonstrates
the export pipeline, not a newly rendered moving-cover correction.

The initial TTS run reached approximately **2,692 MiB app/engine RSS**, with the
separate shared Ollama processes reaching **5,398 MiB RSS**. Lowest observed system
available memory was **1.32 GiB**, and total system swap reached **8.17 GiB** in that
window. These are sampled observations with other applications running; swap is
system-wide and RSS does not measure GPU/unified-memory allocation. The preview
render window peaked at roughly 500 MiB app/engine RSS. Resource sampling has been
stopped; raw observations remain in `resources.jsonl`.

## Remaining quality and tuning work

- The automatic cover is a static union rectangle. It can blur substantially more
  picture than necessary. Time-varying cover tracks would reduce this area; they
  are not implemented by this repair.
- Local translation still needs review: the sample translated `包菜` as “củ cải”
  rather than cabbage. OCR confidence does not establish translation accuracy.
- TTS is the dominant delay. Measure model unload/reload and shortening retries,
  then reduce avoidable switching between F5 and Ollama under the 16 GiB budget.
  Do not increase concurrency without measuring peak memory.
- Overflow recovery was used successfully by shortening/merging one line and
  disabling speech on the excerpt's two clipped boundary cues. This does not prove
  all naturally timed sentences fit automatically.
- Native controls and playback were verified. Audio capture was unavailable to
  this model, so no listening-based voice-clone or pronunciation rating is claimed.
- The final QA project intentionally contains the newly approved raw OCR and needs
  Translation/Voice again. Its previously completed export remains on disk.

## Validation and deliverable

- Engine suite: **1,372 passed, 21 skipped** (149.63 s).
- UI suite: **305 passed**, 42 files (13.38 s).
- Packaging tests: **88 passed** again after the final verifier change.
- Changed Python modules: Ruff and mypy passed; scoped ESLint had no errors
  (existing Fast Refresh export warnings remain). `git diff --check` passed.
- Final TypeScript/Vite and native release builds passed. The final wheel and
  executable were installed into the stopped isolated bundle, then re-signed.
- Deep/strict code-signature verification passed. The updated native app launched,
  connected its engine and completed the final OCR/activation/playback checks.
- Bundle validation exposed avoidable I/O: the Mach-O detector read every complete
  resource file just to inspect its first four bytes. It now reads four bytes per
  file; Ruff and all packaging tests passed after this change.
- The additional whole-resource verifier scan was stopped after several minutes;
  this bundle has 64,192 resource files. Do not count that scan as passed. The
  independent `codesign --verify --deep --strict` check passed, as did native
  startup and job execution. Further packaging verification latency remains open.

App: `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-16-ocr-ui-qa/FrameFlow.app`.
No commit, push or replacement of the user's original installed bundle was made.
