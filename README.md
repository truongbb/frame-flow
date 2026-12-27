# FrameFlow

**Local-first desktop app for localizing short-form video into Vietnamese.**

FrameFlow takes short videos from Bilibili, Douyin, RedNote (Xiaohongshu), TikTok, Facebook or
YouTube, or files you already have. It reads the burned-in Chinese subtitles (OCR) or transcribes the speech (ASR), translates
them into Vietnamese, generates a Vietnamese voice-over, lets you review everything in one studio screen,
and renders the final MP4 with FFmpeg on your own machine. With the default local stack, no
content leaves your computer apart from the video downloads themselves.

| | |
|---|---|
| **Platforms** | macOS (Apple Silicon) · Windows 11 x64 |
| **Runs on** | Your computer only — no server, no account required for the default setup |
| **Default stack** | Ollama (`qwen3:8b`) for translation · F5-TTS (`f5-tts-vi-vivoice`) for voice |
| **Optional cloud** | Anthropic Claude (translation) · Azure TTS (voice) |
| **Status** | Phase 1 · unsigned personal build |

> **Status.** Automated tests pass. The manual acceptance items in
> [`docs/phase-1-acceptance-report.md`](docs/phase-1-acceptance-report.md) are still marked
> *unverified*. Builds are not code-signed.

---

## Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Privacy and data](#privacy-and-data)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Development](#development)
- [Testing](#testing)
- [Packaging](#packaging)
- [Releases](#releases)
- [Command-line interface](#command-line-interface)
- [Documentation](#documentation)
- [Limitations](#limitations)
- [Responsible use](#responsible-use)
- [License](#license)

---

## Features

### Import
- Paste several links at once (Bilibili, Douyin, RedNote, TikTok, Facebook, YouTube) or add local
  video files, then **Download all**. Videos from the last three are fetched at up to Full HD.
- Downloads use `yt-dlp`, which can be updated or rolled back from **Settings**. A lightweight
  proxy copy is created for fast preview.
- Per-platform cookies for sign-in-only content are stored encrypted.

### Video studio
Opening a video hides the app sidebar and shows one screen, with the video and its timeline always
visible. The left rail switches between **Regions & masks**, **Text style**, **Subtitles**,
**Audio & voice**, **AI** and **Logs** (shortcuts `1`–`6`). The top bar holds the save state, undo
and redo, a ⋯ menu and one primary action that follows the video's state. Leaving with unsaved
changes asks whether to save them first.

- Scrub to a frame with subtitles and **draw the subtitle box** directly on the video. That one box:
  1. is the region OCR reads the Chinese subtitles from;
  2. generates a **blur** (or solid-colour) mask that hides the original subtitles;
  3. is where the Vietnamese subtitles are placed — preview and final render share the same layout.
- Draw additional **logo boxes** (blur or fill) and add a **watermark** (text or image).
- Adjust font size, colour, outline and background; balance original audio against the
  Vietnamese voice; separate vocals from background music (HDemucs) to mute or duck the original
  speech while keeping the music; add your own background music; crop, zoom or flip the image; trim
  the start and end; choose the output aspect ratio.
- Choose a voice. F5-TTS (default) **requires a reference voice**: a 3–15 s clip plus its exact
  transcript, uploaded for that video or taken from a preset applied at import. The reference
  applies to that video only. Azure TTS offers its built-in voices instead.
- Edit subtitle text and timing with undo/redo.
- Live ASS subtitle preview with JASSUB (approximate); **Render preview** produces an exact FFmpeg
  render.
- **Apply** or **save presets**. Presets store the boxes too, so videos from the same channel only
  need a quick check.
- **Start processing** runs extraction → translation → voice-over → preview render. **Start all
  ready** on the batch page runs every video that is ready.

Each video moves through `Downloading` → `Needs setup` → `Ready to start` → `Processing` →
`Review` → `Done` (or `Failed`).

### Subtitle extraction
- OCR of burned-in subtitles (RapidOCR, `rapidocr-ppocrv4-zh`).
- Speech recognition (faster-whisper, `faster-whisper-large-v3-turbo`), optionally on the
  separated vocal track.
- Hybrid OCR + ASR mode, and import of embedded subtitle tracks.

### Translation and voice-over
- Line-by-line translation that keeps the original timing and source text; per-preset glossary.
- Reading-speed estimates: lines that would overrun are shortened, or borrow adjacent silence, so
  the voice fits its time slot.
- Paid providers have a daily spending cap and a confirmation step when it is unclear whether a
  request was billed, so nothing is sent twice.

### Rendering
- Local MP4 rendering with a bundled, integrity-checked FFmpeg.
- Resumable jobs: completed steps — especially paid ones — are never repeated after an
  interruption.

### Language and appearance
- The app starts in Vietnamese. Switch to English in **Settings → General → Language**
  (*Cài đặt → Chung → Ngôn ngữ*); the change applies at once and is remembered on this computer.
- Light, dark or system theme.

### Also included
A **Diagnostics** page (runtime, FFmpeg, yt-dlp, model folder), model installation and
reinstallation in **Settings → Models**, and a configurable model folder.

---

## How it works

```
 Link or file ──► Download ──► Set up video ──► Extract ──► Translate ──► Voice-over ──► Review ──► Render MP4
                 (yt-dlp)     (boxes, voice,    (OCR/ASR)   (Ollama or    (F5-TTS or    (studio)   (FFmpeg)
                               style, preset)               Claude)       Azure)
```

Every step runs as a resumable background job in the local engine. Progress streams to the UI
over a local WebSocket.

---

## Installation

Download the build for your platform from the
[Releases](https://github.com/truongbb/frame-flow/releases) page.

**macOS (Apple Silicon)** — open `FrameFlow_<version>_aarch64.dmg` and drag FrameFlow into
*Applications*. The build is unsigned: on first launch, right-click the app and choose **Open**
(or use *System Settings → Privacy & Security → Open Anyway*).

**Windows 11 x64** — run `FrameFlow-<tag>-windows-x64-setup.exe` for the normal per-user install,
with Start menu shortcuts and an uninstaller. If you need a no-install copy, extract
`FrameFlow-<tag>-windows-x64-portable.zip` into its own folder and run `frameflow-desktop.exe`.
If SmartScreen warns you, choose **More info → Run anyway**.

### First launch

Release builds are kept small, so the local AI engines are not included in the download. On first
launch FrameFlow installs them in the background — OCR, speech recognition, vocal separation and
F5-TTS libraries, pinned by hash in the app's lock files — into the app data folder
(`runtime-packages/`). This needs an internet connection and takes a few minutes; until it
finishes, those features report that their library is not installed. Later launches reuse the
installed libraries and only download what an app update adds. The **Prepare local processing**
dialog then offers to download the default models; you can also install them from
**Settings → Models**.

For free local translation, install [Ollama](https://ollama.com) on the same machine and pull the
model:

```sh
ollama pull qwen3:8b
```

FrameFlow connects to Ollama over the loopback interface only. After installing or restarting the
engine, open **Diagnostics** to confirm that the runtime, FFmpeg, yt-dlp and the model folder are
healthy. See [`docs/phase-1-operations.md`](docs/phase-1-operations.md) for operations details.

---

## Quick start

1. **Create a project** — pick a folder that will hold the project's videos and outputs.
2. **Import** — *New batch* → paste links or add files → optionally pick a preset under
   *Pre-fill setup* → **Download all**.
3. **Set up each video** — open the video → draw the subtitle box over the Chinese text (and
   logo boxes if needed) → adjust text, audio and voice → **Save** → **Start processing**.
   Videos created from a preset that already has a subtitle box are *Ready to start*; just press
   **Start all ready** on the batch page.
4. **Review** — open the video again to fix translations, timing or voice; **Render preview** for a
   draft.
5. **Render** — **Export full video** in the studio, or **Render all ready** on the batch page, then
   **Open output folder** to get the MP4.

The labels above are the English ones; the app starts in Vietnamese (see
[Language and appearance](#language-and-appearance)).

---

## Privacy and data

- With the default local stack, your content never leaves your machine, apart from downloading
  videos and one-time downloads of models and libraries.
- If you enable Anthropic Claude or Azure TTS, the subtitle lines to translate or speak are sent
  to that provider.
- API keys live in the operating system keychain. Platform cookies are encrypted with a
  keychain-held key and decrypted only temporarily (in `$AD/tmp/credentials`) during a download.

**App data folder (`$AD`)**

| | Path |
|---|---|
| macOS | `~/Library/Application Support/app.frameflow.desktop` |
| Windows | `%APPDATA%\app.frameflow.desktop` |

It holds the database (`frameflow.db`), logs (`logs/`), temporary files (`tmp/`), encrypted cookies
(`credentials/<platform>.cookies.enc`) and preset attachments (`presets/`). The local processing
engines live in `runtime-packages/`; quit FrameFlow and delete that folder to reinstall them from
scratch on the next launch. Videos, intermediate
files and renders live in **each project's folder**.

**Backup** — quit FrameFlow, then copy `frameflow.db*` (including the WAL/SHM files), `$AD/presets/`
and every project folder. A restore needs all three.

Never commit cookies, API keys, videos or acceptance data to this repository.

---

## Architecture

```
┌────────────────────────────────────────────────┐
│  Tauri 2 shell (Rust)                          │
│  windows, file dialogs, lifecycle, sidecar     │
│  ┌──────────────────────────────────────────┐  │
│  │ UI: React 19 + TypeScript + Vite         │  │
│  │ zustand · JASSUB (ASS subtitle preview)  │  │
│  └────────────────────┬─────────────────────┘  │
└───────────────────────┼────────────────────────┘
       HTTP + WebSocket on 127.0.0.1 (random port, token-authenticated)
┌───────────────────────┴────────────────────────┐
│  Engine: Python 3.12 · FastAPI sidecar         │
│  SQLite · job queue · yt-dlp · FFmpeg          │
│  OCR / ASR / separation · translation · TTS    │
└────────────────────────────────────────────────┘
```

- **Shell** — Tauri 2 and Rust manage the window and the engine process. The engine listens only
  on loopback, on a random port, behind an auth token.
- **UI** — React, TypeScript and Vite. API types are generated from the engine's OpenAPI schema
  (`apps/desktop/src/lib/api/schema.d.ts`); never edit them by hand.
- **Engine** — Python 3.12, FastAPI, Pydantic and SQLite (migrations run on start-up), with a
  resumable job queue and WebSocket progress.
- **Packaging** — a prebuilt Python runtime (`pbs-uv`) with pinned FFmpeg and yt-dlp
  (`packaging/pins`).

---

## Repository layout

```
apps/desktop/            Desktop app
  src/                   React UI (features: studio, sources, jobs, presets, settings, diagnostics, projects;
                         components: ui, app; i18n)
  src-tauri/             Tauri/Rust shell and sidecar management
engine/frameflow/        Python engine
  api/                   FastAPI routes and schemas
  domain/                Domain models (presets, render spec, jobs, sources…)
  db/                    SQLite, migrations, repositories
  jobs/                  Queue, job chains, workers, cleanup
  media/                 sources, extraction (OCR/ASR), separation, localization,
                         render (FFmpeg/ASS), tts_local (F5), models (catalog/install)
  providers/             Translation/TTS adapters: ollama, anthropic, f5, azure
  services/              Application services (intake, presets, setup, start, render…)
packaging/               Runtime build, pinned tools, bundle verification
tests/                   engine/ (pytest), ui/ (vitest), packaging/
docs/                    Design, plans, feasibility results, operations, release checklist
```

---

## Development

### Prerequisites

| Tool | Version |
|---|---|
| Python | 3.12, managed with [`uv`](https://docs.astral.sh/uv/) |
| Node.js | 24.x (`engines` in `package.json`, `.node-version`) |
| pnpm | 11.25.0 (`packageManager`; available through `corepack`) |
| Rust | 1.99.0 (`rust-toolchain.toml`) |
| FFmpeg | on `PATH`, for media tests in development |

Windows also needs the Visual Studio C++ Build Tools and the MSVC Rust toolchain.

### Install dependencies

```sh
uv sync --extra dev    # engine + dev tools (ruff, mypy, pytest)
pnpm install           # UI
```

Optional engine extras: `ocr`, `asr`, `separation`, `tts-local`
(e.g. `uv sync --extra dev --extra ocr`).

### Run in development

Debug builds run the engine from source through `FRAMEFLOW_SIDECAR_CMD` (a JSON argv array):

```sh
FRAMEFLOW_SIDECAR_CMD="[\"uv\",\"run\",\"--project\",\"$PWD\",\"python\",\"-m\",\"frameflow.sidecar\"]" \
  pnpm --filter desktop tauri dev
```

The engine starts its job worker automatically; set `FRAMEFLOW_JOB_WORKER=0` to disable it. To run
the UI alone in a browser (no engine): `make ui-dev`.

### Conventions

- API routes are synchronous `def` functions that use `ERROR_RESPONSES` and project scoping like
  the existing routes.
- After changing the API schema, run `make api-types`; never hand-edit `openapi.json` or
  `schema.d.ts`.
- Every user-visible string goes through `t()`, with keys in both `i18n/vi.ts` and `i18n/en.ts`.
- Styling uses Tailwind tokens only: no arbitrary values, and inline styles only for the run-time
  geometry listed in `tests/ui/hygiene/allowlist.ts`. Icons come from `components/app/icons.ts`.
  `make ui-lint` and `make ui-test` enforce these.
- Tests must not call paid APIs or download real models.

---

## Testing

```sh
make check
```

| Target | Runs |
|---|---|
| `engine-lint` | `ruff check` |
| `engine-typecheck` | `mypy` |
| `engine-test` | `pytest` (engine) |
| `packaging-test` | packaging tests |
| `api-types-check` | regenerates API types and fails if they differ from the committed ones |
| `ui-typecheck`, `ui-lint`, `ui-test` | `tsc`, `eslint`, `vitest` |
| `rust-test` | `cargo test` for the Tauri shell |

Live tests are opt-in through environment variables, e.g. `FRAMEFLOW_TEST_OLLAMA=1`.

---

## Packaging

`packaging/build-config.toml` builds a minimal runtime: the optional engines (`ocr`, `asr`,
`separation`, `tts-local`) are listed as `lazy_extras`, so the bundle ships only their hashed lock
files (`runtime/optional/`) and the app installs them on first launch.

macOS (Apple Silicon):

```sh
make bundle TARGET=aarch64-apple-darwin
make verify-bundle TARGET=aarch64-apple-darwin \
  RESOURCES="apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/macos/FrameFlow.app/Contents/Resources"
```

The DMG is written to `apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/`.
`make bundle` fetches the pinned tools, builds the Python runtime and then the Tauri app, so the
first run takes a while and needs plenty of disk space. The Windows (`x86_64-pc-windows-msvc`)
procedure is in [`docs/phase-1-release-checklist.md`](docs/phase-1-release-checklist.md) and
[`.github/workflows/release.yml`](.github/workflows/release.yml).

---

## Releases

Releases are built by GitHub Actions when a tag matching `vMAJOR.MINOR.PATCH` is pushed:

```sh
git tag v1.0.0
git push origin v1.0.0
```

Each [release](https://github.com/truongbb/frame-flow/releases) contains auto-generated notes and:

| Asset | Platform |
|---|---|
| `FrameFlow-<tag>-windows-x64-setup.exe` | Windows 11 x64 installer |
| `FrameFlow-<tag>-windows-x64-portable.zip` | Windows 11 x64 |
| `FrameFlow_<version>_aarch64.dmg` | macOS, Apple Silicon |
| `SHA256SUMS.txt` | Checksums for verifying downloads |

The desktop app checks the signed release feed at launch. In **Settings → About**, you can disable
automatic checks, enable automatic downloads, review release notes, and confirm installation and
restart. The update feed is generated only when both platform updater packages and their signatures
are present in the release.

### Release gate

Every production release follows this gate:

0. Check that the repository secrets `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` exist. The key needs a non-empty password: the Tauri CLI cannot sign with a key whose password is empty. Keep a backup of both outside GitHub; without them, installed apps can never accept another update.
1. Commit and push the code and synchronized version changes to `main`.
2. Create and push a `vMAJOR.MINOR.PATCH` tag. A manual `workflow_dispatch` run creates a draft for testing; it is not a public updater release.
3. Wait for the `FrameFlow release` workflow to finish successfully on both Windows and macOS.
4. Check the public release assets for the Windows installer and portable ZIP, macOS DMG, updater packages, `.sig` files, and `SHA256SUMS.txt`.
5. Verify `https://github.com/truongbb/frame-flow/releases/latest/download/latest.json` returns HTTP 200 and contains both `windows-x86_64` and `darwin-aarch64` entries before announcing the release.

If `latest.json` or either platform signature is missing, the desktop app cannot check for updates even when the normal downloads are present.

The tag also sets the version in the app and in the DMG's name. Builds without a tag keep the
version in the source files.

To build both platforms without a release, run the `FrameFlow release` workflow by hand
(`gh workflow run release.yml --ref main`). The files go to a draft release named
`build-<run>-<commit>`, which only people with write access can see; no tag is created.

---

## Command-line interface

The engine ships a CLI (bundled in the app's resources; in development use
`uv run python -m frameflow`).

> From source, the CLI defaults to a `FrameFlow` data folder (e.g.
> `~/Library/Application Support/FrameFlow`), which is **not** the desktop app's folder. To share
> projects and presets with the app, point it at the app's folder with `FRAMEFLOW_APP_DATA="$AD"` or
> `--app-data "$AD"` (for `run`, `cleanup` and `relocate-project`).

| Command | Purpose |
|---|---|
| `doctor` | Print a JSON diagnostics report; exit code 1 on errors |
| `migrate` | Run database migrations (`make migrate APP_DATA=…`) |
| `run` | Run a batch headlessly: `run --project <project> --preset "<preset name>" [--app-data "$AD"] <link/file…> [--render-ready]` (`--preset` takes a preset **name** from the active database) |
| `cleanup` | Remove intermediate files that are no longer referenced |
| `relocate-project` | Update paths after moving a project folder (quit the app first) |
| `acceptance` | Read-only tool that collects acceptance evidence |

---

## Documentation

| Document | Description |
|---|---|
| [`docs/frame-flow-phase-1-design.md`](docs/frame-flow-phase-1-design.md) | Phase 1 overall design |
| [`docs/superpowers/plans/`](docs/superpowers/plans/) | Implementation plans (M1–M8 and later work) |
| [`docs/superpowers/specs/`](docs/superpowers/specs/) | Feature specifications |
| [`docs/phase-1-feasibility-results.md`](docs/phase-1-feasibility-results.md) | Feasibility results (OCR, ASR, TTS, packaging…) |
| [`docs/phase-1-operations.md`](docs/phase-1-operations.md) | Operations: install/uninstall, diagnostics, yt-dlp, moving projects, backup |
| [`docs/phase-1-release-checklist.md`](docs/phase-1-release-checklist.md) | Build and acceptance checklist for macOS and Windows |
| [`docs/phase-1-acceptance-report.md`](docs/phase-1-acceptance-report.md) | Acceptance results |
| [`docs/phase-2-backlog.md`](docs/phase-2-backlog.md) | Phase 2 backlog (e.g. automatic publishing) |

---

## Limitations

Not in Phase 1: automatic subtitle-region detection, multiple voices per speaker, multi-language
output, and automatic publishing to Facebook or TikTok.

## Responsible use

FrameFlow is a personal tool. You are responsible for having the rights to download, modify and
republish any content you process. FrameFlow does not bypass platform access controls.

## License

No open-source license has been granted. All rights reserved.
