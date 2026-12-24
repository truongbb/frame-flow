# UI redesign: final pass

Date: 2026-12-24. Machine: Apple Silicon Mac, macOS 27.3, 8 cores, under heavy load from unrelated work.

## How it was checked

The UI ran from the dev server in a browser against the engine from the built app bundle, with its own
data folder and a 12-second 720×1280 test video with Chinese captions. The owner's data was not used.
Window sizes: 1440×920 and the minimum, 1120×720. Screenshots stay outside the repository.

## What was exercised

| Area | Result |
| --- | --- |
| Projects, project page, new batch, presets, every Settings section, Diagnostics | Open and render. In English, no leftover Vietnamese UI copy; no horizontal overflow; no unnamed visible control |
| Studio panels: boxes, text, subtitles, audio, AI, logs | Open and render |
| Subtitle extraction (OCR) | Ran to completion with live progress; read the captions correctly |
| Render preview, Review video, Export full video | Completed; the rendered preview plays in its dialog |
| Approve a line, undo, unsaved badge, Save, leave dialog, draft after reload | Work |
| Save as preset | Saved and listed |
| Light and dark theme, Vietnamese and English | Studio seen in both themes; other screens mostly in light |

`impeccable detect` on `apps/desktop/src`: no findings.

## Found and fixed

- A portrait video stretched the studio and pushed the export buttons and the timeline out of the window.
- In the minimum window the stage was clipped; the subtitle rows now shrink first.
- Vietnamese subtitles never drew on the stage: the preview font was not shipped with the UI.
- Review video led to a panel without a player for manual videos. It now opens the rendered preview, pauses
  the stage, keeps the studio shortcuts out of the dialog, says when unsaved edits make it out of date,
  and reports a file it cannot load, with a retry.
- The open panel was not marked in the rail.
- Contrast below WCAG AA: destructive buttons in the dark theme, muted text in the light theme, and the
  primary button's hover in the dark theme. `tests/ui/styles/contrast.test.ts` now guards the pairs.
- The shell gave the engine 60 seconds to start; under load it needed slightly more. The limit is 180 seconds.

## Sizes

| Asset | Before the redesign | Now |
| --- | --- | --- |
| CSS | 91 KB (17 KB gzip) | 58 KB (11 KB gzip) |
| JS | 522 KB (163 KB gzip) | 1,134 KB (346 KB gzip) |
| Preview font | not shipped | 622 KB |

## Not covered

- AI review and AI auto runs, voice generation, translation, and downloads from Bilibili or Douyin were not run live.
- The impeccable audit and critique reports, and the full screenshot set in the plan, were not produced.
- The Windows build was not tried by hand.
- `codesign --verify --deep --strict` fails on the app bundle. It fails the same way on the build installed before the redesign.

## Known small issues

- Some engine messages (for example the ViZipVoice and VieNeu-TTS notices) appear in one language whatever the UI language is.
- An extraction that fails for a missing library shows only "Failed" in the subtitles panel, without the reason.
