# Free local translation (Ollama) and voice (F5-TTS) — design v3

Date: 2026-12-13. Branch `feat/local-providers` from `47ca47a`. Supersedes the F5-only draft
(reviewed by Codex 2026-12-13: 2 P1, 9 P2/P3; tagged [C#]). v3 answers the round-2 review
(10 findings, tagged [R2-#]); "Amendments v3" at the end overrides earlier sections where they differ.

## User decisions (2026-12-13)
- Everything must be free: no paid API is ever called unless the user configures one explicitly.
- Translation: local LLM through Ollama (the user installs Ollama and pulls the model).
- Voice: F5-TTS Vietnamese, run in the app's own Python environment (no second environment);
  personal, non-commercial use; the user uploads the reference voice and its transcript.

## Evidence
- Ollama 0.40.22 with `qwen3:8b` (Q4_K_M) on M1 16 GB, FrameFlow's prompt revision 1 and JSON
  schema, temperature 0, seed 42, `think: false`: 17 RedNote cues in 2 requests, IDs always
  complete and in order, no Chinese characters left, ~10 s per request, shortening 1.7 s.
  `qwen2.5:7b` left Chinese characters in 4/17 lines and mistranslated food names — rejected.
  Remaining weakness: dish names (馒头 → "bánh mì"); the preset glossary fixes those.
- F5: upstream `f5-tts==1.2.0` (MIT code) on numpy 2.5.5 / torch 2.15.0 / torchaudio 2.11.1 (the
  app's locked versions), MPS: six accepted-demo sentences with identical durations, 10–12 s each,
  model load 7.4 s (`docs/feasibility/f5-new-stack/`: script, report, README). Listening comparison by the user pending.
- F5 weights: `hynt/F5-TTS-Vietnamese-ViVoice@57ebac495a15cbbe7f8eff2f7e42df5320995105`
  `model_last.pt` 1,348,597,231 B sha256 `b57eccca05a7b9e31d672efd6796de842208574e1fef8e068794428dd9771371`
  (its `ema_model_state_dict` equals the accepted local weights 364/364 tensors) and `config.json`
  11,337 B sha256 `031ab4b5cab593dfba597551159b7d6594f2cb6acf2fabf5897d56c3e695d2ea` (byte-identical to
  the accepted `vocab.txt`). Licence CC-BY-NC-SA-4.0.
  Vocos: `charactr/vocos-mel-24khz@0feb3fdd929bcd6649e0e7c5a688cf7dd012ef21` `pytorch_model.bin`
  54,365,991 B sha256 `97ec976ad1fd67a33ab2682d29c0ac7df85234fae875aefcc5fb215681a91b2a`, `config.yaml`
  461 B sha256 `da9033922f969a47f0c160010226919e59f27761fd5066f3828d46de6650b0fc`. Licence MIT. [C13]

## 1. Local providers in the M4 provider layer
- `AdapterCapabilities` gains defaulted fields: `local: bool = False` (no network beyond loopback,
  no billing), `requires_key: bool = True`, and `availability()` is a separate cheap call returning
  `{available: bool, reason: str | None}` that never imports torch on an API thread. [C12]
- Settings: for `local` adapters `unit_price`/`daily_cap` must be null, no SpendLimit row; credential
  routes answer 409 when `requires_key` is false; `build_*_for_config` skips the keystore read.
  The desktop Providers section hides key, price and cap controls and the no-cap warning for local
  adapters and shows availability instead. [C12]
- First start seeds two provider settings when none exist: `ollama` (translation, adapter
  `ollama_local`, model `qwen3:8b`) and `f5` (tts, adapter `f5_local`). Domain defaults change from
  `"local"` to these IDs (`TranslationProfile.provider="ollama"`, `VoiceSettings.provider="f5"`); the
  old value `"local"` never resolved to a provider, so no stored setting changes meaning.
- Paid providers keep the existing ledger unchanged. Historical ProviderRequest rows are never
  acknowledged or rewritten because a source now uses a local provider. [C-final]

### Local call path (shared by translation and voice) [C3]
`run_local_call(db, ctx, *, pre_check, call)`:
1. One transaction: `check_attempt_fence` for the job/attempt, then the same currency check the paid
   path uses (`pre_send_validate`). Any failure → no inference.
2. `ctx.cancel.raise_if_cancelled()`; run `call()`; `raise_if_cancelled()` again.
3. No ProviderRequest row, no spend check, never `PROVIDER_OUTCOME_UNKNOWN`. Results are promoted by
   the existing fenced attachment/promotion code exactly as today.
Errors: `LOCAL_PROVIDER_UNAVAILABLE` (Ollama not reachable / extra not installed),
`LOCAL_MODEL_MISSING` (Ollama model not pulled / F5 model not installed), `TTS_LOCAL_OOM`
(user-actionable, not auto-retried), `TTS_LOCAL_FAILED`. None is in `AUTO_RETRY_CODES`. [C9]

## 2. Translation adapter `ollama_local`
- HTTP to `http://127.0.0.1:11434` only (host fixed; option `base_url` refused unless loopback),
  `POST /api/chat` with `format = TRANSLATION_SCHEMA`, `think: false`, `options.temperature = 0`,
  `options.seed = 42`, `num_ctx = 8192`, system prompt = `SUPPORTED_PROMPT_REVISIONS[rev]`.
- Model identity: the model's digest from `GET /api/tags` is resolved on the first attempt, frozen in
  `localization_runs` and included in the request hash; a changed digest on retry →
  `DEPENDENCIES_STALE` (same rule as other frozen provider config).
- Validation: existing ID/order checks; a line still containing CJK characters is attached with
  `review_status = needs_review` (never silently accepted, never dropped).
- Availability: `GET /api/version` (2 s timeout) and model present in `/api/tags`.

## 3. Shortening never escalates to a paid call [C1]
`auto_shorten` uses the source's translation provider. If the voice provider is local and the
translation provider is not local, shortening is skipped and the cue is reported as overflow
(`needs_review`). With the seeded defaults both are local, so shortening runs through Ollama.

## 4. F5 model and inference
- `ModelArea` and the capability `ModelState.area` literal add `"tts"`; generated API types and the
  Models screen get a TTS group; NC licences show a non-commercial notice. Catalog entry
  `f5-tts-vi-vivoice` with the four files above (vocab from the repo's `config.json`). [C6]
- `F5Engine` (in-process, `media/tts_local/`): loads with `torch.load(weights_only=True)` from the
  installed generation, Vocos from local files, `HF_HUB_OFFLINE=1`. It does NOT call upstream
  `preprocess_ref_audio_text` or `torchaudio.load`: reference audio is read with soundfile, already
  normalized at upload (24 kHz mono, ≤ 15 s, no trimming), transcript used verbatim. [C10]
- Recipe v1 (versioned, part of cache identity): sequential calls (no thread pool), one call per
  chunk, `nfe_step` 32, `cfg_strength` 2.0, `sway_sampling_coef` -1, speed option (default 0.65),
  float32, `torch.manual_seed(42)` before each chunk, peak limit 0.95, output 24 kHz → existing
  `AudioOps.normalize`. Text is split at sentence/comma boundaries into chunks of ≤ 120 characters;
  cancellation is checked between chunks; one chunk is the uninterruptible unit (~≤ 20 s on M1);
  cancelling a job therefore waits at most one chunk. [C7][C10]
- Heavy-model lease [C8]: a process-wide `HeavyModelLease` owns at most one resident heavy model
  (F5, Whisper, HDemucs). Acquiring a different one releases the previous holder (drop references,
  `gc.collect()`, `torch.mps/cuda.empty_cache()`), never while that holder is inside inference. F5 is
  also released after 10 minutes without use.
- OOM (`torch.OutOfMemoryError`, MPS "out of memory") → release lease → `TTS_LOCAL_OOM`. [C9]

## 5. Reference voices [C2][C5]
- Migration 0007 (see Amendments v3, R2-1): preset-asset kind and project-artifact kind CHECKs allow
  `voice_reference`; nullable `transcript TEXT` column on preset assets, required (1–500 chars) for
  that kind and null otherwise.
- Upload (`POST /presets/{id}/assets`, kind `voice_reference`, fields `file` + `transcript`): FFmpeg
  probe, 3–15 s, any channel count; stored normalized to 24 kHz mono PCM16 WAV; sha256 of the
  normalized file. Content route serves it for playback.
- `VoiceSettings` gains `reference_asset_id: UUIDStr | None = None` (preset level).
- Freeze at batch intake (the existing watermark path in `services/presets.py`): the reference asset
  is copied into the project as an artifact of kind `voice_reference`, remapped before
  `applied_preset` is persisted, and the source's `localization_settings.voice` stores
  `reference_artifact_id`, `reference_sha256` and `reference_text`. Synthesis never reads the preset
  library. Copying, retention (cross-preset references), deletion and content authorization are
  extended together with fonts/watermarks.
- Editor saves that change `localization_settings.voice` validate the reference artifact belongs to
  the project and its hash/text match (today `services/editor/save.py` stores it unchecked).

## 6. TTS request and cache identity [C2][C4][C11]
- `TTSRequest` gains `reference: ReferenceVoice | None` (`path`, `sha256`, `transcript`) resolved by
  the handler from the source's frozen settings; adapters that need none ignore it.
- `localization_runs` for a local TTS job freezes a `synthesis_identity`: provider/adapter, pinned F5
  model (`PinnedModel` via `require_pinned`, generation + file hashes), reference sha256 + transcript,
  effective options, seed and recipe version. `raw_tts_key`, `check_voice_dependencies` and refits
  compute the key from this same identity function; `check_voice_dependencies` derives it from the
  source settings plus the currently installed pinned model (no file reads).
- Reinstalling the model with identical file hashes keeps the identity; a different generation makes
  existing raw audio stale for future runs only (existing source voices are reported missing, not
  deleted).
- Refit-only voice jobs (`segment_ids=[]`) need neither the model nor the reference audio: they use
  cached raw artifacts keyed by the frozen identity. Enqueue checks for model/reference apply only
  when synthesis may run.

## 7. Packaging
- Extra `tts-local`: `f5-tts==1.2.0`, vocos, x_transformers, torchdiffeq, ema_pytorch, safetensors,
  hydra-core, soundfile, cached_path, transformers, pydub, librosa, rjieba, pypinyin, unidecode, tqdm
  and the upstream import-time training modules (matplotlib, wandb, accelerate, datasets).
  gradio, bitsandbytes, torchcodec and transformers_stream_generator are removed with
  `[tool.uv] override-dependencies` false markers. `ALLOWED_EXTRAS` and `build-config.toml` add it.
- Ollama is not bundled; Diagnostics reports `LOCAL_PROVIDER_UNAVAILABLE` with install/start hints.

## 8. Tests (fakes unless stated)
- Local path: no ProviderRequest/spend/key; fence + currency checked before inference; cancel before
  and between chunks; stale edit during inference → cache only.
- Ollama adapter with a loopback fake server: schema request body, CJK → needs_review, refused
  non-loopback base_url, unreachable → LOCAL_PROVIDER_UNAVAILABLE, digest change → stale.
- Shortening: local voice + paid translation → no translation call, overflow reported.
- Reference voices: upload validation, freeze/remap, delete owning preset while a batch uses it,
  editor-save validation.
- Identity: same identity across synthesis, voice_deps and refit; reinstall behaviour.
- Models: `/models` and Models screen with four areas.
- Opt-in real runs: `FRAMEFLOW_TEST_OLLAMA=1` (one chunk through local Ollama) and
  `FRAMEFLOW_TEST_MODELS_DIR` (one F5 sentence offline).

## Risks
CC-BY-NC-SA licence (surfaced, not enforced); voice rights (user's responsibility, surfaced);
Windows/CUDA/VRAM unverified; bundle size grows; translation quality on dish names needs a glossary.

## Amendments v3 (answers Codex round 2)

**[R2-1] Migration number.** Migrations are positional (`db/migrate.py`): the new file is
`0007_local_providers.sql`, `SCHEMA_VERSION = 7`. Test: upgrade a populated schema-6 database
(artifacts, preset assets, frozen batches) and assert foreign keys and rows survive both CHECK
table rebuilds (`PRAGMA foreign_key_check` empty).

**[R2-2] Keyless enqueue.** `requests._check_provider` consults the adapter spec's
`capabilities.requires_key`; for keyless adapters it checks `availability()` instead of the
keystore. Tests: translation and non-empty voice enqueue succeed with an empty keystore for
`ollama_local`/`f5_local`, and still fail `PROVIDER_NOT_CONFIGURED`/key_missing for paid adapters.

**[R2-3] Defaults and compatibility.**
- Every startup seeds each missing default provider *by ID* (`ollama`, `f5`) without touching
  existing rows or user-defined IDs (including a user's own `local`).
- Python domain defaults and the desktop preset form default to `ollama`/`f5`.
- Legacy placeholder [R3]: one function `effective_provider_id(conn, stored_id, role)` is the only
  way any code turns a stored provider ID into a provider row: a stored `"local"` that matches no
  provider row resolves to the seeded default for that role (`translation → ollama`, `tts → f5`); a
  provider row with ID `local` is used as is; any other ID is returned unchanged. Every reader uses
  it — enqueue checks (`requests.py`), worker freezing (`translate_handler.py`, `tts_handler.py`),
  `check_voice_dependencies`, assembly and promotion, and the raw-key/identity computation — so a
  source whose stored settings say `"local"` sees the same provider everywhere. Stored presets,
  frozen batches and `localization_runs` are never rewritten; a frozen run records the resolved ID.
  Test: a source with stored `"local"` translates, synthesizes, and `check_voice_dependencies`
  reports the produced voices ready and the track assembled.

**[R2-4] Synthesis identity.**
- *Content identity* (cache key, dependency checks): adapter + recipe version + the catalog
  `ModelSpec` content (model_id, version, every file sha256 — static data, no file I/O) + reference
  sha256 + transcript + effective options + seed. Reinstalling identical files keeps it; a catalog
  version change gives a new identity for future synthesis only; raw audio keyed by the old
  identity is reported missing, never deleted.
- *Executable locator* (generation directory) is resolved only when synthesis actually runs, via
  `require_pinned`, never from `check_voice_dependencies` or assembly/promotion.
- The source's frozen voice settings plus the static catalog let refit, dependency checks and
  assembly recompute the identity without the model installed and without file reads.

**[R2-5] Ollama execution pinning.** At the first attempt the handler resolves the tag's digest
(`/api/show`), then creates a job-owned alias `frameflow-<job_id>` with `POST /api/copy`; every
translation and shortening call of that job (all chunks, retries) uses the alias, so the executed
weights are the frozen digest even if the user re-pulls the tag mid-job. The alias digest is
re-checked before each call; a mismatch → `DEPENDENCIES_STALE`. Aliases are deleted when the job
reaches a terminal state and swept at startup (`frameflow-*` with no live job). Daemon calls never
happen inside a SQLite write transaction.

**[R2-6] Memory across the daemon boundary.** One policy owner (`LocalResourcePolicy`):
before F5/Whisper/HDemucs load, it asks Ollama to unload every model it reports loaded
(`/api/ps`, then `keep_alive: 0`); before any Ollama call it releases the in-process heavy lease.
Ollama calls send `keep_alive: "60s"`. Covered by tests for: overflow shortening inside a TTS job
(F5 → Ollama → F5), alternating translate/TTS jobs, and cancellation mid-sequence.

**[R2-7] Cancellation contract.** `TTSProvider.synthesize` gains a keyword `cancel: CancelToken |
None = None` (paid adapters ignore it). The F5 adapter drives the chunk loop and calls
`cancel.raise_if_cancelled()` between chunks. Chunking: split at sentence/clause punctuation to
≤ 120 characters, else at the last whitespace, else hard-split at 120 characters. A single native
call is not interruptible; the documented recovery boundary for a wedged inference is restarting
the engine (existing `restart_sidecar` command; startup recovery then marks the attempt
interrupted). No latency bound is claimed.

**[R2-8] Local HTTP client.** A dedicated `make_loopback_client()`: `trust_env=False`, no proxy
mounts, `follow_redirects=False`, base URL must parse to the literal host `127.0.0.1` or `::1`
(the name `localhost` is rejected). Test with `HTTP_PROXY`/`ALL_PROXY` set and `NO_PROXY` unset that
the production client still connects directly. Trust assumption: Ollama runs on this machine
under the user's account; loopback does not prove anything about the daemon's own behaviour.

**[R2-9] Desktop reference-voice workflow.** Preset editor → Voice section, when the provider's
adapter is `f5_local`: upload audio + transcript (required), inline validation errors, playback,
select/replace/remove, persists `voice.reference_asset_id`. `PresetAssetField` gains the
`voice_reference` kind with the transcript field. Acceptance test (vitest + engine API test): save
preset with reference → create batch → source settings carry the frozen reference artifact,
hash and transcript. The Providers settings section shows Ollama availability with the install /
start / pull hints, and F5 model status with a link to Models.

**[R2-10] Evidence.** `docs/feasibility/f5-new-stack/` and `docs/feasibility/ollama-translation/`
carry the probe scripts, exact commands, dependency inventory and measured reports (no audio or
model files).

**[C9 follow-up]** `LOCAL_PROVIDER_UNAVAILABLE`, `LOCAL_MODEL_MISSING`, `TTS_LOCAL_OOM` are added to
`NEEDS_USER_ACTION_CODES`; none to `AUTO_RETRY_CODES`.
