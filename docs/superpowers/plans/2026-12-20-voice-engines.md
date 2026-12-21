# Three Voice-Cloning Engines (F5 · ViZipVoice · VieNeu-TTS) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every video clones its library reference voice with one of three local engines — ViZipVoice (default), F5 or VieNeu-TTS — chosen in Settings → Workflow and overridable per video in Setup, used by Manual, AI review and AI auto alike.

**Architecture:** The engine *is* a TTS provider id (`f5`, `vizip`, `vieneu`) backed by an adapter (`f5_local`, `vizip_local`, `vieneu_local`). ViZipVoice runs in the engine process on the bundled torch/vocos stack through a vendored inference subset; VieNeu runs in a separate `python -I -S` worker process whose packages live in their own app-data directory. A source's *effective engine* (per-video override, else the Settings value) replaces the frozen `voice.provider` of every voice-cloning source wherever voice settings are read; TTS jobs and AI runs freeze the engine when they start. Because the provider id is part of the raw voice cache key, an engine change makes old voice audio non-current without extra bookkeeping.

**Tech Stack:** Python 3.12, FastAPI, SQLite (`engine/frameflow`); React 19 + TypeScript + Vitest, Tauri 2 (`apps/desktop`); uv locks; macOS arm64 only.

**Spec:** `docs/superpowers/specs/2026-12-20-voice-engines-design.md` (Vietnamese; §7 and §9 are binding). Read it with this plan.

## Global Constraints

- Engine ids / provider ids: `vizip`, `f5`, `vieneu`. Adapters: `vizip_local`, `f5_local`, `vieneu_local`. Display labels: `ViZipVoice`, `F5`, `VieNeu-TTS`. Settings default: `vizip`.
- Migration 0017 sets `source_videos.voice_engine='f5'` for **every existing video** (§9.1). New videos have `NULL` (= follow Settings).
- Never fall back to another engine. Effective engine not installed → TTS fails with `LocalModelMissing("<Label> chưa được cài. Mở Models để cài")`; AI runs pause (`waiting_review`) with the same text (§7.3, anti-goal 2).
- No download without a click in Models (anti-goal 4). Runtime code must set `HF_HUB_OFFLINE=1` and pass local paths; nothing may call `hf_hub_download`/`snapshot_download`.
- F5 audio and F5 cache keys must not change (§9.6): F5 identity ignores `seed_variant`; existing F5 tests pass unmodified.
- Bundled versions must stay: torch 2.15.0, torchaudio 2.11.1, tokenizers 0.23.3, transformers 5.24.1, vocos 0.1.0, onnxruntime 1.32.0, numpy 2.5.5 (anti-goal 1).
- VieNeu libraries never enter `runtime-packages` or `runtime/optional/` (its lock lives in `runtime/isolated/`). Worker argv: `[sys.executable, "-I", "-S", "-B", <vieneu_worker.py>, "--packages", <dir>]`.
- Reference clip limits stay 3–15 s (`MIN_REFERENCE_MS`/`MAX_REFERENCE_MS`), never trimmed. VieNeu ignores the transcript.
- torchaudio must not load/save files (no torchcodec): read/write audio with soundfile or `wave`.
- Model install preflight: free bytes on the models volume ≥ model size + `extra_disk_bytes` + 1 GiB (§9.3). The TTS 8 GB runtime check is unchanged.
- "Sẵn sàng" = adapter `availability(config).available` (model state `installed`, i.e. manifest + sizes; full hashes are verified by `require_pinned` at synthesis) plus, for VieNeu, the runtime marker matching the shipped lock (§9.8).
- Spec-given UI copy, verbatim: `Engine giọng`, `Theo Settings (<Label>)`, `Sẵn sàng`, `Chưa cài`, `Voice cần gen lại`, `<Label> chưa được cài. Mở Models để cài`. Button to Models: `Mở Models`. Other new copy follows the surrounding (English) UI.
- Pinned sources (do not change without re-hashing):
  - ViZipVoice code: `github.com/iamdinhthuan/ViZipvoice` commit `7c09abc215c775ea0c6377bd018e90aa45bddcc8` (Apache-2.0). Weights: HF `contextboxai/ViZipvoice` revision `7903dcb99d5a17c2e59a0ef5f7db32de4bed357b`.
  - soe-vinorm models: HF `vinhdq842/soe-vinorm` revision `cb9705bd465a4e60d75c2e267dd1f846cd0ad9cb` (MIT); package `soe-vinorm==0.3.2`.
  - VieNeu: `vieneu==3.9.0` (wheel sha256 `5ba67ff2f0cb4b98d722b8d9bee34483b73f73a8ba1cc32043f95bf1c6a71d21`); HF `pnnbao-ump/VieNeu-TTS-v3-Turbo` revision `b5daee790bf7f94da74232259b4d8388dd2b80a7` (Apache-2.0); codec HF `OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX` revision `ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae` (Apache-2.0).
- Tests: `.venv/bin/python -m pytest tests/engine -q -p no:cacheprovider --deselect tests/engine/test_runtime.py::test_engine_never_resolves_media_tools_or_spawns_sys_executable`; packaging: `.venv/bin/python -m pytest tests/packaging -q`; UI: `cd apps/desktop && PATH=/opt/homebrew/opt/node@24/bin:$PATH node_modules/.bin/vitest run ../../tests/ui` and `node_modules/.bin/tsc --noEmit`. No test downloads a model or needs torch; real-model tests are opt-in via env vars and skipped otherwise.
- After API schema changes: `.venv/bin/python -m frameflow.api.export_openapi apps/desktop/src/lib/api/openapi.json` then `apps/desktop/node_modules/.bin/openapi-typescript apps/desktop/src/lib/api/openapi.json -o apps/desktop/src/lib/api/schema.d.ts`.
- The worktree carries uncommitted earlier work: stage only the files of the task when committing.

## Review Focus

1. **A run or job already in flight when the engine changes** keeps its frozen engine to the end; only the next run/job uses the new one (§9.5) — pinned in Task 12 (`test_running_tts_job_keeps_frozen_engine`) and Task 13 (`test_ai_run_keeps_engine_frozen_at_start`).
2. **Existing installs after upgrade**: old videos keep F5 voice (no regeneration), the new `lhotse`/`soe-vinorm` wheels reach an already-populated `runtime-packages` without reinstalling torch — Task 3 (`test_activate_runtime_installs_only_missing_lock_entries`) and Task 11 (`test_migration_pins_existing_sources_to_f5`).
3. **VieNeu worker dies, hangs or prints to stdout** (library logging): the job fails with a TTS error, the dead worker is evicted, the next attempt starts a fresh worker — Task 9 (`test_worker_death_is_reported_and_next_load_restarts`, `test_library_stdout_does_not_corrupt_protocol`, `test_request_timeout_kills_worker`).
4. **Interrupted or failed VieNeu library install** leaves no half directory and can be retried from Models — Task 8 (`test_failed_runtime_install_removes_staging_and_keeps_previous`).
5. **Engine chosen but not installed, in every mode**: no silent F5 fallback — Task 12 (`test_uninstalled_engine_fails_tts_without_fallback`) and Task 13 (`test_ai_synthesis_pauses_when_engine_not_installed`).

---

## File Structure

| File | Responsibility |
|---|---|
| `engine/frameflow/domain/voice_engine.py` (new) | Engine enum, labels, adapter map, `apply_voice_engine`, not-installed copy |
| `engine/frameflow/media/models/catalog.py` | ViZipVoice + VieNeu `ModelSpec`s; `runtime`, `extra_disk_bytes` fields |
| `engine/frameflow/media/models/install.py`, `handler.py`, `media/setup.py` | Disk preflight; runtime installer hook before activation |
| `engine/frameflow/optional_runtime.py` | `pip_install_locked`, lock-entry delta install for `runtime-packages` |
| `pyproject.toml`, `uv.lock` | `lhotse`, `soe-vinorm` in `tts-local`; uv overrides |
| `engine/frameflow/media/tts_local/identity.py` | Clone adapter set, per-engine recipe constants, seed-aware identity |
| `engine/frameflow/providers/tts_local_clone.py` (new) | Shared chunk/lease/OOM/CPU-recovery loop extracted from F5 |
| `engine/frameflow/media/tts_local/vizip/` (new, vendored) | ViZipVoice inference subset + LICENSE/NOTICE |
| `engine/frameflow/media/tts_local/vizip_engine.py` (new) | `ViZipEngine` (load / reference / chunk / encode / close) |
| `engine/frameflow/providers/tts_vizip.py` (new) | `vizip_local` adapter |
| `engine/frameflow/media/tts_local/vieneu_runtime.py` (new) | Isolated package dir: paths, marker, install |
| `engine/frameflow/media/tts_local/vieneu_worker.py` (new) | Stdlib-only worker script (JSON lines) |
| `engine/frameflow/media/tts_local/vieneu_engine.py` (new) | `VieneuEngine` client that owns the worker process |
| `engine/frameflow/providers/tts_vieneu.py` (new) | `vieneu_local` adapter |
| `packaging/isolated/vieneu.in`, `vieneu-overrides.txt`, `vieneu.lock.txt` (new); `packaging/scripts/build_runtime.py` | Hashed isolated lock, copied to `runtime/isolated/` |
| `engine/frameflow/config.py`, `bundle_env.py` | `isolated_runtime_dir` setting / env |
| `engine/frameflow/db/migrations/0017_voice_engines.sql` (new) | Override column, frozen-engine columns, F5 pin |
| `engine/frameflow/db/repositories/workflow.py`, `domain/workflow.py`, `api/routes/workflow.py`, `api/schemas/workflow.py`, `api/schemas/sources.py`, `services/source_view.py` | Settings value, per-video override, effective engine, engine status API |
| `engine/frameflow/media/localization/voice_engine.py` (new) | `effective_localization_settings`, `voice_engine_statuses` |
| TTS pipeline call sites (Task 12) and AI call sites (Task 13) | Read effective settings; freeze engine |
| `apps/desktop/src/features/settings/WorkflowSection.tsx`, `ProvidersSection.tsx`, `features/sources/VideoSetupPage.tsx`, `features/editor/ApproximationNotice.tsx`, `features/settings/api.ts` | UI |

---

### Task 1: Engine domain and pinned catalog entries

**Files:**
- Create: `engine/frameflow/domain/voice_engine.py`
- Modify: `engine/frameflow/media/models/catalog.py`
- Test: `tests/engine/test_voice_engine_domain.py`, `tests/engine/test_model_catalog.py`

**Interfaces:**
- Produces:
  - `class VoiceEngine(StrEnum): vizip = "vizip"; f5 = "f5"; vieneu = "vieneu"`; `VoiceEngineField = Annotated[VoiceEngine, Field(strict=False)]`; `DEFAULT_VOICE_ENGINE = VoiceEngine.vizip`; `ENGINE_ORDER = (VoiceEngine.vizip, VoiceEngine.f5, VoiceEngine.vieneu)`
  - `ENGINE_LABELS: dict[VoiceEngine, str]`, `ENGINE_ADAPTERS: dict[VoiceEngine, str]`, `ENGINE_MODEL_IDS: dict[VoiceEngine, str]`, `ENGINE_SUPPORTS_SEED = {vizip: True, f5: False, vieneu: True}`
  - `CLONE_PROVIDER_IDS: frozenset[str]`, `CLONE_ADAPTERS: frozenset[str]`, `is_clone_provider(provider_id: str) -> bool`, `is_clone_adapter(adapter: str) -> bool`
  - `apply_voice_engine(voice: VoiceSettings, engine: VoiceEngine) -> VoiceSettings` — unchanged object when `voice.provider` is not a clone provider or already equals the engine; otherwise a copy with `provider=engine.value, model="default", voice_id="default"` (reference fields kept).
  - `not_installed_message(engine: VoiceEngine) -> str` → `f"{ENGINE_LABELS[engine]} chưa được cài. Mở Models để cài"`
  - catalog: `VIZIP_MODEL_ID = "vizipvoice-vi"`, `VIENEU_MODEL_ID = "vieneu-tts-v3-turbo"`; `ModelSpec` gains trailing fields `runtime: str | None = None`, `extra_disk_bytes: int = 0`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_voice_engine_domain.py
def test_apply_voice_engine_switches_only_clone_providers():
    base = VoiceSettings(provider="f5", model="f5-tts-vi-vivoice", voice_id="reference")
    switched = apply_voice_engine(base, VoiceEngine.vizip)
    assert (switched.provider, switched.model, switched.voice_id) == ("vizip", "default", "default")
    assert apply_voice_engine(base, VoiceEngine.f5) is base
    azure = VoiceSettings(provider="azure", voice_id="vi-VN-HoaiMyNeural")
    assert apply_voice_engine(azure, VoiceEngine.vieneu) is azure

def test_engine_tables_cover_every_engine():
    assert DEFAULT_VOICE_ENGINE is VoiceEngine.vizip
    assert [ENGINE_LABELS[e] for e in ENGINE_ORDER] == ["ViZipVoice", "F5", "VieNeu-TTS"]
    assert CLONE_ADAPTERS == {"vizip_local", "f5_local", "vieneu_local"}
    assert not_installed_message(VoiceEngine.vizip) == "ViZipVoice chưa được cài. Mở Models để cài"
```

Add to `tests/engine/test_model_catalog.py`:

```python
def test_vizip_and_vieneu_entries_are_pinned():
    vizip = spec(VIZIP_MODEL_ID); vieneu = spec(VIENEU_MODEL_ID)
    files = {f.rel_path: f for f in vizip.files}
    assert files["checkpoint-1860000.pt"].sha256 == "d8b78bceaecd3242caae618e37452cdc0fd0c9d5173592b2915ea9317aaf7209"
    assert files["checkpoint-1860000.pt"].size_bytes == 245595990
    assert {"config.json", "tokens.txt", "vocos/pytorch_model.bin", "vocos/config.yaml",
            "vinorm/abbreviation_expander/v0.2/config.json",
            "vinorm/abbreviation_expander/v0.2/scorer.onnx", "vinorm/nsw_detector/crf.pkl"} <= set(files)
    assert vieneu.runtime == "vieneu" and vieneu.extra_disk_bytes == 700 * 1024**2
    assert all("/resolve/" in f.url and len(f.sha256) == 64 for s in (vizip, vieneu) for f in s.files)
    assert (vizip.default, vieneu.default) == (True, False)
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/engine/test_voice_engine_domain.py tests/engine/test_model_catalog.py -q` — Expected: FAIL (ImportError).

- [ ] **Step 3: Implement** `domain/voice_engine.py` and the catalog entries. Catalog values (URL prefix `https://huggingface.co/<repo>/resolve/<revision>/`):

ViZipVoice (`area="tts"`, `backend="vizipvoice"`, `version="vizip-7903dcb"`, `default=True`, license `"Apache-2.0 (ViZipVoice weights, from k2-fsa/ZipVoice); MIT (Vocos); MIT (soe-vinorm models)"`):

| rel_path | source path | sha256 | size |
|---|---|---|---|
| `checkpoint-1860000.pt` | contextboxai/ViZipvoice `checkpoint-1860000.pt` | `d8b78bceaecd3242caae618e37452cdc0fd0c9d5173592b2915ea9317aaf7209` | 245595990 |
| `config.json` | `config.json` | `51ceecd4492af00cb4474f791becdc67b76937156cfdf15c3bf8b67474169a0b` | 1463 |
| `tokens.txt` | `tokens.txt` | `64683ba389911a7576bcd32a37fcfa658f3e4fd14c721065b202d44ed63267c7` | 1600 |
| `vocos/pytorch_model.bin`, `vocos/config.yaml` | same URLs/hashes/sizes as the F5 entry | | |
| `vinorm/abbreviation_expander/v0.2/config.json` | vinhdq842/soe-vinorm `abbreviation_expander/v0.2/config.json` | `6f3ccd58c231e689b18a23894315db4a1f1a96f3e70ba409e9ac0189754aab53` | 84384 |
| `vinorm/abbreviation_expander/v0.2/scorer.onnx` | `abbreviation_expander/v0.2/scorer.onnx` | `ee395aacb9525bb043ebe1f28f230900ab449d01b7f2449451f7c29f23575de4` | 3519480 |
| `vinorm/nsw_detector/crf.pkl` | `nsw_detector/crf.pkl` | `d51161b768183f51937009d31c5d5788e113cefe6eeb652282c997f1e3061b6e` | 791570 |

VieNeu (`backend="vieneu"`, `version="v3turbo-b5daee7"`, `default=False`, `runtime="vieneu"`, `extra_disk_bytes=700 * 1024**2`, license `"Apache-2.0 (VieNeu-TTS v3 Turbo); Apache-2.0 (MOSS-Audio-Tokenizer-Nano)"`):

| rel_path | source | sha256 | size |
|---|---|---|---|
| `onnx_update/vieneu_prefill.onnx` | pnnbao-ump repo, same path | `27f8b064f6b57b5448e95d095f1959588c005d614678045c2b97ecccf3b7a0f7` | 324499 |
| `onnx_update/vieneu_decode_step.onnx` | | `bedc379cea61ea5d616312750d95ad3924e055856662d19187a889a5edc24ceb` | 306134 |
| `onnx_update/vieneu_acoustic_cached.onnx` | | `f631e3387c788c3d8b9a5ac5df94952af5bc4c4d1049ff8a751e76a246fff2d4` | 7207223 |
| `onnx_update/vieneu_backbone_shared.data` | | `c7c072193db33d0542457e2612c7272c44c4279d1cafaf0aa4c379964911db2f` | 415319040 |
| `onnx_update/vieneu_v3_heads.npz` | | `fb22484baa424bbb775133a6e5f0d00d6299b2b256fbe3312a864b85b9aed01e` | 52219622 |
| `onnx_update/config.json` | | `17d89d414ee302a82db7b330bf57b4cdf8541569392119c81f552178cafcb79b` | 2152 |
| `onnx_update/tokenizer.json` | | `6cc6bcbe380b8c37bd9f2514e37c5dfa3e00e122c6e3125dae5c4afe48e39158` | 22320 |
| `speaker_encoder.onnx` | | `a6ac6a63997761ae2997373e2ee1c47040854b4b759ea41ec48e4e42df0f4d73` | 28303423 |
| `denoiser.onnx` | | `b7621953291cfe05e695a9c0ff4255aa2f93239fc17c26627e18b7b6b8f72f0b` | 42661414 |
| `codec/moss_audio_tokenizer_decode_full.onnx` | OpenMOSS codec repo, file at root | `0fbbafe3fd4afa2a019af5c5ced204af6e2d1db044fa40f021525d2aee95b4ac` | 681902 |
| `codec/moss_audio_tokenizer_decode_shared.data` | | `e69d52e0f4e84ca27850557ee54face46632d3a5a16c89bd246c7c408466dcad` | 44198912 |
| `codec/moss_audio_tokenizer_decode_step.onnx` | | `9527c86a29e1837edec1f74db57d5eeaadb3a715af3382703566460afed25855` | 351400 |
| `codec/moss_audio_tokenizer_encode.onnx` | | `eadea4a645abdcf98714c7aead122ee2ce7da6e080f9f80b977cd1ca8e19473a` | 815775 |
| `codec/moss_audio_tokenizer_encode.data` | | `aa751265b2bab2887eac224484546b194875aa7494b607115439b3dc6b228a2c` | 44507136 |
| `codec/codec_browser_onnx_meta.json` | | `3e291c883bb7d11ff2fe8e964e3e495519760358859f35c951254c7741592731` | 17036 |

- [ ] **Step 4: Run** the same command — Expected: PASS. Also run `tests/engine/test_models.py` (ModelSpec change) — PASS.
- [ ] **Step 5: Commit** `feat(tts): voice engine domain and pinned ViZipVoice/VieNeu catalog entries`.

---

### Task 2: Model install disk preflight

**Files:**
- Modify: `engine/frameflow/media/models/install.py`, `engine/frameflow/errors.py`
- Test: `tests/engine/test_models.py`

**Interfaces:**
- Produces: `ErrorCode.MODEL_DISK_SPACE_LOW`, `class ModelDiskSpaceLow(FrameFlowError)` (status 409); `prepare_model_install(..., free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free)` — raises before creating the staging directory when `free_bytes(<nearest existing ancestor of staging_dir>) < spec.size_bytes + spec.extra_disk_bytes + GIB`.

- [ ] **Step 1: Write the failing test**

```python
def test_install_refuses_without_model_size_plus_one_gib(tmp_path, registry, fake_downloader):
    need = registry.get_spec("m1").size_bytes + 1024**3
    with pytest.raises(ModelDiskSpaceLow) as e:
        prepare_model_install(registry, "m1", downloader=fake_downloader, staging_dir=tmp_path / "s",
                              cancel=CancelToken(), progress=lambda f: None, free_bytes=lambda p: need - 1)
    assert "GB" in str(e.value) and fake_downloader.calls == []
    assert not (tmp_path / "s" / "m1").exists()
    prepare_model_install(registry, "m1", downloader=fake_downloader, staging_dir=tmp_path / "s",
                          cancel=CancelToken(), progress=lambda f: None, free_bytes=lambda p: need)
```

(Use the fixtures already in `test_models.py`; add `extra_disk_bytes` to the counted size.)

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/engine/test_models.py -q` — FAIL.
- [ ] **Step 3: Implement.** Message: `f"Not enough free disk space to install {model_id}: needs {need/GIB:.1f} GB free, {free/GIB:.1f} GB available."`
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(models): check free space before installing a model`.

---

### Task 3: tts-local dependencies and delta install of `runtime-packages`

**Files:**
- Modify: `pyproject.toml`, `uv.lock`, `engine/frameflow/optional_runtime.py`
- Test: `tests/engine/test_optional_runtime.py` (new), `tests/packaging/test_tts_local_lock.py` (new)

**Interfaces:**
- Produces:
  - `lock_entries(text: str) -> dict[str, str]` — maps normalized `name==version` to that requirement's full block (requirement line + its `--hash` continuation lines), comments dropped.
  - `installed_distributions(package_root: Path) -> set[str]` — normalized `name==version` from `*.dist-info` directory names.
  - `pip_install_locked(python: Path, requirements: Path, target: Path, *, run: Callable[[list[str]], None], upgrade: bool) -> None` — argv `[python, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-deps", "--require-hashes", *(["--upgrade"] if upgrade else []), "--target", target, "-r", requirements]`.
  - `activate_runtime(...)` (same signature): marker `{"version": 2, "locks": {stem: sha256}}`. Marker matches → only `sys.path` insert. Otherwise insert the existing `package_root` into `sys.path` (if it exists) and, in the background thread, write a temp requirements file with only the lock blocks missing from `installed_distributions` and run `pip_install_locked(..., upgrade=True)` once; then write the marker. Unchanged packages (torch) are never reinstalled.

- [ ] **Step 1: Write the failing tests**

```python
def test_activate_runtime_installs_only_missing_lock_entries(tmp_path, monkeypatch):
    # package_root has torch-2.15.0.dist-info and numpy-2.5.5.dist-info; lock lists torch, numpy, lhotse
    calls = []
    monkeypatch.setattr(optional_runtime, "_run_pip", lambda argv: calls.append(argv))
    activate_runtime(resources, app_root, python_executable=py); wait_for_installer()
    req = Path(calls[0][calls[0].index("-r") + 1]).read_text()
    assert "lhotse==2.0.1" in req and "torch==" not in req and "numpy==" not in req
    assert json.loads((app_root / "runtime-packages/.installed.json").read_text())["version"] == 2

def test_activate_runtime_with_matching_marker_spawns_nothing(tmp_path, monkeypatch): ...
    # assert calls == [] and str(package_root) in sys.path

def test_lock_entries_keep_hash_lines():
    text = 'torch==2.15.0 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\n    # via foo\n'
    assert lock_entries(text) == {"torch==2.15.0": 'torch==2.15.0 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\n'}
```

```python
# tests/packaging/test_tts_local_lock.py — reads uv.lock with tomllib
def test_tts_local_resolution_keeps_bundled_versions():
    v = {p["name"]: p["version"] for p in tomllib.load(open("uv.lock", "rb"))["package"]}
    assert (v["torch"], v["torchaudio"], v["tokenizers"], v["transformers"], v["vocos"],
            v["onnxruntime"], v["numpy"]) == ("2.15.0", "2.11.1", "0.23.3", "5.24.1", "0.1.0", "1.32.0", "2.5.5")
    assert v["soe-vinorm"] == "0.3.2" and "lhotse" in v
    assert "vieneu" not in v and "gradio" not in v
```

- [ ] **Step 2: Run** both files — FAIL.
- [ ] **Step 3: Implement.** In `pyproject.toml` add to `tts-local`: `"lhotse>=2.0,<3"`, `"soe-vinorm==0.3.2"`. Add to `[tool.uv] override-dependencies`: `"numpy>=1.26,<3"`, `"onnxruntime>=1.20,<2"`, `"huggingface-hub>=0.33,<2"` (soe-vinorm caps numpy<2, onnxruntime<1.20, hub<1.0; FrameFlow passes its own model path so the hub cap is irrelevant), with a comment saying why. Run `uv lock` and confirm the packaging test. Then refactor `optional_runtime.py` to the interfaces above (`_run_pip(argv)` is the module-level subprocess seam).
- [ ] **Step 4: Run** — PASS; also `tests/engine/test_runtime.py` — PASS.
- [ ] **Step 5: Commit** `feat(runtime): add ViZipVoice deps and install only missing locked wheels`.

---

### Task 4: Seed-aware synthesis identity for clone engines

**Files:**
- Modify: `engine/frameflow/media/tts_local/identity.py`, `engine/frameflow/media/localization/fitting.py`, `engine/frameflow/providers/base.py`
- Test: `tests/engine/localization/test_engine_identity.py` (new)

**Interfaces:**
- Produces (identity.py):
  - `VIZIP_ADAPTER = "vizip_local"`, `VIENEU_ADAPTER = "vieneu_local"`
  - ViZipVoice recipe v1: `VIZIP_RECIPE_VERSION = 1`, `VIZIP_BASE_SEED = 666`, `VIZIP_NUM_STEP = 16`, `VIZIP_GUIDANCE_SCALE = 1.0`, `VIZIP_T_SHIFT = 0.5`, `VIZIP_TARGET_RMS = 0.1`, `VIZIP_FEAT_SCALE = 0.1`, `VIZIP_DEFAULT_SPEED = 1.0`, `VIZIP_MIN_SPEED = 0.5`, `VIZIP_MAX_SPEED = 1.5`, `VIZIP_MAX_CHUNK_CHARS = 200`, `VIZIP_GAP_MS = 180`, `VIZIP_FADE_IN_MS = 20`, `VIZIP_FADE_OUT_MS = 80`, `VIZIP_OUTPUT_RATE = 24000`
  - VieNeu recipe v1: `VIENEU_RECIPE_VERSION = 1`, `VIENEU_BASE_SEED = 42`, `VIENEU_TEMPERATURE = 0.8`, `VIENEU_TOP_K = 25`, `VIENEU_TOP_P = 0.95`, `VIENEU_MAX_CHUNK_CHARS = 256`, `VIENEU_GAP_MS = 150`, `VIENEU_OUTPUT_RATE = 48000`
  - `engine_seed(adapter: str, seed_variant: int) -> int | None` (F5 → None)
  - `vizip_speed(options: Mapping[str, str]) -> float`, `validate_vizip_options(options) -> dict[str, list[str]]`
  - `synthesis_identity(config, voice, *, seed_variant: int = 0) -> dict | None` — F5 branch unchanged; vizip: `{adapter, recipe_version, model{model_id,version,files}, model_id, reference_sha256, reference_text, options{speed}, seed}`; vieneu: same without `reference_text` and with `options: {}`.
- `raw_tts_key(*, text, config, voice, seed_variant: int = 0) -> str`; `TTSRequest.seed_variant: Annotated[int, Field(ge=0, le=99)] = 0`.

- [ ] **Step 1: Write the failing tests**

```python
def test_f5_key_ignores_seed_variant(): assert raw_tts_key(text="x", config=f5, voice=v, seed_variant=3) == raw_tts_key(text="x", config=f5, voice=v)
def test_vizip_key_changes_with_seed_variant_and_provider():
    a = raw_tts_key(text="x", config=vizip, voice=v); b = raw_tts_key(text="x", config=vizip, voice=v, seed_variant=1)
    assert a != b and a != raw_tts_key(text="x", config=f5, voice=v)
    assert synthesis_identity(vizip, v, seed_variant=1)["seed"] == 667
def test_vieneu_key_ignores_transcript():
    assert raw_tts_key(text="x", config=vieneu, voice=v) == raw_tts_key(text="x", config=vieneu, voice=v.model_copy(update={"reference_text": "khác"}))
def test_vizip_speed_validation():
    assert validate_vizip_options({"speed": "1.6"}) == {"speed": ["Must be a number from 0.5 to 1.5"]}
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/engine/localization/test_engine_identity.py tests/engine/localization/test_f5_local.py -q` — new tests FAIL.
- [ ] **Step 3: Implement** (model spec lookup generalizes `f5_catalog_spec` to `catalog_spec(model_id)`; keep `f5_catalog_spec` as a thin alias so F5 tests are untouched).
- [ ] **Step 4: Run** — PASS, F5 tests unchanged and green.
- [ ] **Step 5: Commit** `feat(tts): seed-aware identity for ViZipVoice and VieNeu`.

---

### Task 5: Extract the shared local-clone synthesis loop from F5

**Files:**
- Create: `engine/frameflow/providers/tts_local_clone.py`
- Modify: `engine/frameflow/providers/tts_f5.py`
- Test: `tests/engine/localization/test_f5_local.py` (unchanged; regression), `tests/engine/localization/test_local_clone_loop.py` (new)

**Interfaces:**
- Produces:
  - `class CloneRuntime(Protocol)`: attributes `models: ModelRegistry | None`, `load_engine: Callable[[Path], LocalTtsEngine]`, `load_cpu_engine: Callable[[Path], LocalTtsEngine]`, `extra_installed: Callable[[], bool]`, `policy: Callable[[], LocalResourcePolicy]`
  - `@dataclass(frozen=True) class CloneRecipe: lease_prefix: str; default_model_id: str; model_hint: str; extra_hint: str; chunk_limit: int; infer_kwargs: Callable[[TTSRequest], dict[str, object]]`
  - `class LocalCloneSynthesizer: def __init__(self, config: ProviderConfig, recipe: CloneRecipe, runtime: CloneRuntime)`; `billing_units(request) -> 0.0`; `synthesize(request, *, idempotency_key, cancel=None) -> TTSAudio` — the current F5 body, with `split_text(request.text, recipe.chunk_limit)`, lease name `f"{recipe.lease_prefix}:{model_id}:{generation}"`, and `engine.infer_chunk(chunk, ref, **recipe.infer_kwargs(request))`.
  - `clone_availability(config, runtime, recipe) -> ProviderAvailability` (the current `f5_availability` body).
  - `F5Synthesizer(config, runtime=None)` keeps its signature (subclass passing the F5 recipe: `lease_prefix="f5"`, `chunk_limit=MAX_CHUNK_CHARS`, `infer_kwargs=lambda r: {"speed": effective_speed(r.options)}`); `F5Runtime`, `configure_f5_runtime`, `f5_availability`, `F5_ADAPTER_SPEC` keep their names.

- [ ] **Step 1: Write the failing test** (generic loop with a recipe that forwards a seed):

```python
def test_loop_forwards_recipe_kwargs_and_chunk_limit(tmp_path, fake_runtime):
    recipe = CloneRecipe("x", "m", "hint", "extra", 10, lambda r: {"seed": 7 + r.seed_variant})
    LocalCloneSynthesizer(cfg, recipe, fake_runtime).synthesize(req(text="một hai ba bốn năm sáu", seed_variant=2), idempotency_key=None)
    chunks = [e for e in fake_runtime.log if e[0] == "chunk"]
    assert all(len(e[1]) <= 10 and e[2] == {"seed": 9} for e in chunks)
```

(The fake engine records `**kwargs`; reuse `FakeModels` from `test_f5_local.py` by moving it to `tests/engine/localization/fakes.py` only if needed.)

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/engine/localization/test_local_clone_loop.py -q` — FAIL.
- [ ] **Step 3: Implement** the extraction; no behavior change for F5.
- [ ] **Step 4: Run** `tests/engine/localization/test_local_clone_loop.py tests/engine/localization/test_f5_local.py tests/engine/localization/test_resource_safety.py tests/engine/localization/test_resource_arbitration.py` — PASS.
- [ ] **Step 5: Commit** `refactor(tts): share the local clone synthesis loop`.

---

### Task 6: Vendored ViZipVoice inference and `ViZipEngine`

**Files:**
- Create: `engine/frameflow/media/tts_local/vizip/{__init__.py,LICENSE,NOTICE,zipvoice.py,zipformer.py,scaling.py,solver.py,common.py,feature.py,tokenizer.py,infer.py,text.py}`, `engine/frameflow/media/tts_local/vizip_engine.py`
- Test: `tests/engine/localization/test_vizip_vendor.py` (new)

**Interfaces:**
- Consumes: Task 4 recipe constants; `pick_device`, `limit_mps_memory`, `pcm16_wav`, `probe_system_resources` from `media/tts_local/engine.py`.
- Produces:
  - `vizip/text.py`: `cleanup_vietnamese_spacing(text) -> str`, `get_sentence_inference_params(sentence, base_num_step, base_speed) -> tuple[int, float, int]` (verbatim upstream: 1 word → `(max(base,24), 0.6, 1)`, 2–4 words → `(base, 0.8, n)`, else `(base, base_speed, n)`), `normalize_vietnamese_text(text: str, normalizer: Callable[[str], str]) -> str` = `cleanup_vietnamese_spacing(normalizer(text))`.
  - `class ViZipEngine` (satisfies `LocalTtsEngine`): `load(cls, model_dir: Path, *, device: str | None = None) -> ViZipEngine`; `load_reference(path: Path, transcript: str) -> object`; `infer_chunk(text: str, reference: object, *, speed: float, seed: int) -> np.ndarray` (24 kHz float32); `encode(parts: list[object]) -> bytes` (joins with `VIZIP_GAP_MS` silence, fades `VIZIP_FADE_IN_MS`/`VIZIP_FADE_OUT_MS`, peak-limits to `PEAK_LIMIT`, `pcm16_wav(samples, VIZIP_OUTPUT_RATE)`); `close()`.

Vendoring rules (from upstream commit `7c09abc2…`): copy only `models/zipvoice.py`, `models/modules/{zipformer,scaling,solver}.py`, the helpers of `utils/common.py` those modules import, `utils/feature.py` (`VocosFbank`), `SimpleTokenizer` from `tokenizer/tokenizer.py`, `generate_sentence`/`get_vocoder` and the `utils/infer.py` helpers they call, and the text helpers from `vizipvoice.py`. Rewrite imports to `frameflow.media.tts_local.vizip.*`. Remove: `huggingface_hub`, `jieba`, `pypinyin`, `piper_phonemize`, `cn2an`, `inflect`, `tensorboard`/`SummaryWriter`, `k2`, DDP/optimizer/sampler code, Chinese/English normalizers. Replace `torchaudio.load/save` with soundfile. Each `.py` starts with: `# Vendored from https://github.com/iamdinhthuan/ViZipvoice/blob/7c09abc215c775ea0c6377bd018e90aa45bddcc8/<path> (Apache-2.0; derived from k2-fsa/ZipVoice). Modified for FrameFlow: <one line>.` `LICENSE` is upstream's Apache-2.0 text; `NOTICE` names both upstreams.

`ViZipEngine.load`: `HF_HUB_OFFLINE=1`; device as F5 (`cpu` below 4 GiB available, else `pick_device`, MPS memory limit); `SimpleTokenizer(model_dir/"tokens.txt")`; `ZipVoice(**config["model"], vocab_size=…, pad_id=…)`; weights via `torch.load(model_dir/"checkpoint-1860000.pt", map_location="cpu", weights_only=True)["model"]` (the pickle holds only an OrderedDict of fp16 tensors — checked), loaded into the float32 model on CPU, then moved; vocoder from `model_dir/"vocos"`; normalizer `soe_vinorm.SoeNormalizer(model_path=str(model_dir/"vinorm"))` created once. `infer_chunk`: `lhotse.utils.fix_random_seed(seed)` before every chunk; `get_sentence_inference_params` per chunk; `generate_sentence` with the recipe constants; returns samples (validate rate/finite/non-empty like F5).

- [ ] **Step 1: Write the failing tests** (no torch needed):

```python
VENDOR = Path(frameflow.__file__).parent / "media/tts_local/vizip"
def test_vendored_files_carry_attribution():
    assert "Apache License" in (VENDOR / "LICENSE").read_text() and "ZipVoice" in (VENDOR / "NOTICE").read_text()
    for py in VENDOR.glob("*.py"):
        head = py.read_text().splitlines()[0]
        assert "7c09abc215c775ea0c6377bd018e90aa45bddcc8" in head and "Apache-2.0" in head
def test_vendored_code_has_no_network_or_unused_stacks():
    banned = {"huggingface_hub", "jieba", "pypinyin", "piper_phonemize", "cn2an", "inflect", "tensorboard", "k2"}
    for py in VENDOR.glob("*.py"):
        mods = {n.split(".")[0] for n in imported_modules(ast.parse(py.read_text()))}
        assert not mods & banned, py
        assert "torchaudio.load" not in py.read_text() and "torchaudio.save" not in py.read_text()
def test_text_helpers_match_upstream():
    assert cleanup_vietnamese_spacing("Xin chào , bạn !") == "Xin chào, bạn!"
    assert get_sentence_inference_params("Chào.", 16, 1.0) == (24, 0.6, 1)
    assert get_sentence_inference_params("Chào bạn nhé.", 16, 1.0) == (16, 0.8, 3)
    assert get_sentence_inference_params("Hôm nay trời rất đẹp.", 16, 1.0) == (16, 1.0, 5)
    assert normalize_vietnamese_text("a ,b", lambda s: s.upper()) == "A, B"

@pytest.mark.skipif(not os.environ.get("FRAMEFLOW_TEST_VIZIP_DIR"), reason="set FRAMEFLOW_TEST_VIZIP_DIR")
def test_real_vizip_one_sentence_offline():  # pragma: no cover - opt-in
    # dir = installed generation (or HF cache snapshot laid out like it) + reference.wav/.txt
    engine = ViZipEngine.load(root, device="cpu"); ref = engine.load_reference(wav, transcript)
    data = engine.encode([engine.infer_chunk("Bánh bao to vừa hấp xong.", ref, speed=1.0, seed=666)])
    with wave.open(io.BytesIO(data)) as w: assert w.getframerate() == 24000 and w.getnframes() > 0
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/engine/localization/test_vizip_vendor.py -q` — FAIL.
- [ ] **Step 3: Vendor and implement** (fetch upstream files at the pinned commit with `curl` into a scratch dir, edit there, then copy).
- [ ] **Step 4: Run** — PASS (real test skipped). If a local `uv run --extra tts-local` env exists, also run the opt-in test with `FRAMEFLOW_TEST_VIZIP_DIR` pointing at a directory containing the pinned files.
- [ ] **Step 5: Commit** `feat(tts): vendor ViZipVoice inference (Apache-2.0)`.

---

### Task 7: `vizip_local` adapter and provider row

**Files:**
- Create: `engine/frameflow/providers/tts_vizip.py`
- Modify: `engine/frameflow/providers/registry.py`, `engine/frameflow/media/localization/provider_settings.py`, `engine/frameflow/media/localization/jobs.py`
- Test: `tests/engine/localization/test_vizip_local.py` (new), `tests/engine/localization/test_provider_settings_api.py`

**Interfaces:**
- Consumes: Task 5 `LocalCloneSynthesizer`/`CloneRecipe`/`clone_availability`; Task 6 `ViZipEngine`; Task 4 constants.
- Produces: `VIZIP_CAPABILITIES` (`option_keys=["speed"]`, `default_model=VIZIP_MODEL_ID`, `local=True`, `requires_key=False`, `requires_reference=True`, single voice `reference`); `@dataclass VizipRuntime` (fields as `CloneRuntime`, defaults `ViZipEngine.load` / CPU loader / `_extra_installed` = `find_spec` for `torch`, `lhotse`, `soe_vinorm`, `vocos`); `configure_vizip_runtime(runtime)`, `current_vizip_runtime()`; `vizip_availability(config)`; `VizipSynthesizer(config, runtime=None)` with recipe `lease_prefix="vizip"`, `chunk_limit=VIZIP_MAX_CHUNK_CHARS`, `model_hint=not_installed_message(VoiceEngine.vizip)`, `infer_kwargs=lambda r: {"speed": vizip_speed(r.options), "seed": VIZIP_BASE_SEED + r.seed_variant}`; `VIZIP_ADAPTER_SPEC`. `default_registry()` registers it. `seed_default_providers` also seeds `("vizip", tts, "vizip_local", VIZIP_MODEL_ID)`. `media/localization/jobs.py` configures `VizipRuntime(models=ctx.model_registry)` next to F5.

- [ ] **Step 1: Write the failing tests**

```python
def test_vizip_synthesizes_chunks_with_seed(tmp_path, vizip):          # vizip fixture = FakeEngine + FakeModels
    vizip.synth.synthesize(request(text=LONG, seed_variant=1), idempotency_key=None)
    assert {e[2]["seed"] for e in vizip.log if e[0] == "chunk"} == {667}
def test_vizip_missing_model_is_the_spec_message(tmp_path):
    with pytest.raises(LocalModelMissing, match="ViZipVoice chưa được cài. Mở Models để cài"): ...
    assert vizip_availability(cfg).detail == "ViZipVoice chưa được cài. Mở Models để cài"
def test_vizip_metal_oom_recovers_on_cpu(tmp_path, vizip, lease_policy): ...   # mirrors the F5 test
def test_default_providers_include_three_engines(app_db):
    seed_default_providers(app_db)
    adapters = {c.provider_id: c.adapter for c in list_provider_configs(app_db.connection())}
    assert adapters["f5"] == "f5_local" and adapters["vizip"] == "vizip_local"
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/engine/localization/test_vizip_local.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new file plus `test_provider_settings_api.py`, `test_local_providers.py` — PASS (update expected default-provider lists there only where they enumerate seeded rows).
- [ ] **Step 5: Commit** `feat(tts): ViZipVoice local adapter`.

---

### Task 8: VieNeu isolated runtime (lock, packaging, installer, Models hook)

**Files:**
- Create: `packaging/isolated/vieneu.in`, `packaging/isolated/vieneu-overrides.txt`, `packaging/isolated/vieneu.lock.txt`, `engine/frameflow/media/tts_local/vieneu_runtime.py`
- Modify: `packaging/scripts/build_runtime.py`, `engine/frameflow/config.py`, `engine/frameflow/bundle_env.py`, `engine/frameflow/media/models/handler.py`, `engine/frameflow/media/setup.py`
- Test: `tests/engine/localization/test_vieneu_runtime.py` (new), `tests/packaging/test_vieneu_lock.py` (new)

**Interfaces:**
- Consumes: Task 3 `pip_install_locked`; Task 1 `ModelSpec.runtime`.
- Produces:
  - `Settings.isolated_runtime_dir: Path | None` from env `FRAMEFLOW_ISOLATED_RUNTIME_DIR` (absolute); `bundle_env` sets it to `<resources>/runtime/isolated`.
  - `VIENEU_LOCK_NAME = "vieneu.lock.txt"`; `vieneu_packages_dir(app_data_dir: Path) -> Path` = `app_data_dir/"runtimes"/"vieneu"`; `vieneu_lock_path(settings) -> Path | None`; `platform_supported() -> bool` (Darwin + arm64); `vieneu_runtime_installed(app_data_dir, lock: Path | None) -> bool` (marker `.installed.json` `{"version": 1, "lock_sha256": …}` equals the lock's sha256); `install_vieneu_runtime(app_data_dir: Path, lock: Path, python: Path, *, run: Callable[[list[str]], None]) -> None` — staging `runtimes/.vieneu-staging` (removed first), `pip_install_locked(..., upgrade=False)`, marker written last, then swap into place (old dir renamed aside and deleted after the rename); any exception removes staging, keeps a previous complete install, and raises `ModelDownloadFailed("VieNeu-TTS libraries could not be installed. Retry from Models.")`.
  - `ModelInstallHandler(registry, downloader, runtime_installers: Mapping[str, Callable[[CancelToken], None]] | None = None)` — when `spec.runtime` is set, calls its installer **before** `install_model`; unknown runtime → `ModelDownloadFailed`. `media/setup.py` passes `{"vieneu": lambda cancel: ensure_vieneu_runtime(ctx.settings, cancel)}` where `ensure_vieneu_runtime` skips when installed, refuses unsupported platforms / missing lock with `ModelDownloadFailed("VieNeu-TTS runs only in the packaged macOS Apple Silicon app.")`, and runs pip through `run_cancellable_subprocess` with `sys.executable`.
  - Lock: `vieneu.in` = `vieneu==3.9.0` and `tokenizers<0.22`; `vieneu-overrides.txt` = `gradio; python_version < '3'` and `torch; python_version < '3'`; generated by `uv pip compile packaging/isolated/vieneu.in --override packaging/isolated/vieneu-overrides.txt --generate-hashes --python-version 3.12 --python-platform aarch64-apple-darwin -o packaging/isolated/vieneu.lock.txt`. `build_runtime.py` copies it to `runtime/isolated/vieneu.lock.txt` and fails if it is unhashed (`check_requirements_hashed`).

- [ ] **Step 1: Write the failing tests**

```python
def test_runtime_install_writes_marker_last_and_swaps(tmp_path): ...   # fake run creates a file in --target
def test_failed_runtime_install_removes_staging_and_keeps_previous(tmp_path):
    install_ok(tmp_path)  # previous complete install
    with pytest.raises(ModelDownloadFailed): install_vieneu_runtime(tmp_path, lock, py, run=boom)
    assert not (tmp_path / "runtimes/.vieneu-staging").exists()
    assert vieneu_runtime_installed(tmp_path, lock)
def test_changed_lock_marks_runtime_not_installed(tmp_path): ...
def test_model_install_runs_runtime_installer_before_activation(app_ctx, registry_with_runtime_spec):
    # installer raising -> job failed, model pointer not written; installer ok -> activated
```

```python
# tests/packaging/test_vieneu_lock.py
def test_vieneu_lock_is_hashed_and_isolated():
    text = Path("packaging/isolated/vieneu.lock.txt").read_text()
    assert not check_requirements_hashed(text)
    assert "vieneu==3.9.0" in text and re.search(r"^tokenizers==0\.(1\d|2[01])\.", text, re.M)
    assert not re.search(r"^(torch|gradio)==", text, re.M)
    assert not Path("apps/desktop/src-tauri/resources/runtime/optional/vieneu.lock.txt").exists()
```

- [ ] **Step 2: Run** both files — FAIL.
- [ ] **Step 3: Implement**, generate the lock (network to PyPI is allowed for this dev step). Then verify the lock imports without gradio: `uv venv /tmp/vn && uv pip install --python /tmp/vn/bin/python --no-deps --require-hashes -r packaging/isolated/vieneu.lock.txt && /tmp/vn/bin/python -I -c "import vieneu.v3turbo"`. If that import needs a removed package, drop that override line and note the size in the commit message.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(tts): isolated VieNeu runtime installed from Models`.

---

### Task 9: VieNeu worker and client engine

**Files:**
- Create: `engine/frameflow/media/tts_local/vieneu_worker.py`, `engine/frameflow/media/tts_local/vieneu_engine.py`
- Test: `tests/engine/localization/test_vieneu_worker.py` (new) with a fake package under `tests/engine/localization/fake_vieneu/vieneu/__init__.py`

**Interfaces:**
- Protocol (one JSON object per line; worker keeps its real stdout fd for protocol and points `sys.stdout` at stderr before importing vieneu):
  - startup → worker prints `{"ok": true, "ready": true}` after loading, or `{"ok": false, "error": "...", "type": "<ExcName>"}` and exits 1.
  - `{"op": "voice", "path": <wav>}` → `{"ok": true, "voice": "ref"}` (calls `tts.add_voice("ref", path)` once per path; re-registering replaces).
  - `{"op": "infer", "text": str, "seed": int, "out": <wav path>}` → seeds `random` and (if importable) `numpy.random`, `audio = tts.infer(text, voice="ref", temperature=VIENEU_TEMPERATURE, top_k=VIENEU_TOP_K, top_p=VIENEU_TOP_P)`, `tts.save(audio, out)`, → `{"ok": true}`.
  - `{"op": "quit"}` → exits 0. Errors → `{"ok": false, "error": str, "type": name}`; the worker survives ordinary errors.
- Worker CLI: `vieneu_worker.py --packages DIR --model-dir DIR`; inserts `DIR` at `sys.path[0]`; stdlib-only itself; backend loader `load_backend(model_dir) -> tts` sets `HF_HUB_OFFLINE=1`, patches `vieneu._v3_turbo_engine.onnx_runtime_lite.OnnxV3LiteEngine._fetch` to return `model_dir/"codec"` for the codec repo (raise otherwise), then `Vieneu(mode="v3turbo", backend="onnx", backbone_repo=str(model_dir), onnx_dir=str(model_dir/"onnx_update"))` (vieneu 3.9.0 does not forward `codec_dir`). The fake package exposes `Vieneu(**kw)` with `add_voice/infer/save`, and module flags to raise `MemoryError`, print to stdout, sleep, or `os._exit(3)`.
- `class VieneuEngine` (satisfies `LocalTtsEngine`, `device = "cpu"`): `load(cls, model_dir: Path, *, packages: Path, python: Path = Path(sys.executable), timeout_s: float = 300, work_dir: Path | None = None) -> VieneuEngine` (spawns argv per Global Constraints, waits for ready within `timeout_s`); `load_reference(path, transcript) -> object` (transcript ignored); `infer_chunk(text, reference, *, seed: int) -> np.ndarray` (reads the 48 kHz WAV with soundfile); `encode(parts) -> bytes` (joins with `VIENEU_GAP_MS` silence, peak limit, `pcm16_wav(..., VIENEU_OUTPUT_RATE)`); `close()` (sends quit, waits 5 s, then kills; idempotent). Error mapping: reply `type == "MemoryError"` → raise `MemoryError(error)`; other error → `RuntimeError(f"VieNeu-TTS failed: {error}")`; worker exited / EOF → `RuntimeError("VieNeu-TTS worker stopped unexpectedly")`; no reply within `timeout_s` → kill, `RuntimeError("VieNeu-TTS did not respond")`.

- [ ] **Step 1: Write the failing tests** (real subprocess, `sys.executable -I -S`, fake package dir):

```python
def test_worker_round_trip_and_seed(tmp_path): engine = load(tmp_path); ref = engine.load_reference(wav, "ignored")
    a = engine.infer_chunk("xin chào", ref, seed=42); b = engine.infer_chunk("xin chào", ref, seed=42)
    assert np.array_equal(a, b) and len(a) > 0; engine.close(); assert engine.process.poll() is not None
def test_worker_cannot_see_parent_site_packages(tmp_path):  # fake vieneu tries `import fastapi` -> ImportError surfaced as RuntimeError
def test_memory_error_maps_to_out_of_memory(tmp_path): with pytest.raises(MemoryError): ...; assert is_out_of_memory(exc)
def test_library_stdout_does_not_corrupt_protocol(tmp_path): ...  # fake prints garbage on every infer
def test_worker_death_is_reported_and_next_load_restarts(tmp_path):
    with pytest.raises(RuntimeError, match="stopped unexpectedly"): engine.infer_chunk(...)
    assert VieneuEngine.load(...).infer_chunk(...).size > 0
def test_request_timeout_kills_worker(tmp_path): ...  # timeout_s=1, fake sleeps 5
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/engine/localization/test_vieneu_worker.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(tts): VieNeu worker process and client`.

---

### Task 10: `vieneu_local` adapter and provider row

**Files:**
- Create: `engine/frameflow/providers/tts_vieneu.py`
- Modify: `engine/frameflow/providers/registry.py`, `engine/frameflow/media/localization/provider_settings.py`, `engine/frameflow/media/localization/jobs.py`
- Test: `tests/engine/localization/test_vieneu_local.py` (new)

**Interfaces:**
- Consumes: Tasks 5, 8, 9.
- Produces: `VIENEU_CAPABILITIES` (`option_keys=[]`, `default_model=VIENEU_MODEL_ID`, local, keyless, `requires_reference=True`); `@dataclass VieneuRuntime(CloneRuntime fields, app_data_dir: Path | None, lock: Path | None)` whose `extra_installed()` = `platform_supported() and vieneu_runtime_installed(app_data_dir, lock)` and whose `load_engine(dir)` = `VieneuEngine.load(dir, packages=vieneu_packages_dir(app_data_dir))` (`load_cpu_engine` is the same); `vieneu_availability(config)` — unsupported platform → detail `"VieNeu-TTS chỉ chạy trên macOS Apple Silicon"`; runtime or model missing → `not_installed_message(VoiceEngine.vieneu)`; `VieneuSynthesizer(config, runtime=None)` recipe `lease_prefix="vieneu"`, `chunk_limit=VIENEU_MAX_CHUNK_CHARS`, `extra_hint = model_hint = not_installed_message(vieneu)`, `infer_kwargs=lambda r: {"seed": VIENEU_BASE_SEED + r.seed_variant}`; `VIENEU_ADAPTER_SPEC` (`validate_options` rejects any option key). Seed provider `("vieneu", tts, "vieneu_local", VIENEU_MODEL_ID)`; jobs.py configures `VieneuRuntime(models=…, app_data_dir=ctx.settings.app_data_dir, lock=vieneu_lock_path(ctx.settings))`.

- [ ] **Step 1: Write the failing tests**

```python
def test_vieneu_unavailable_until_runtime_and_model(tmp_path): ...  # three cases, detail texts as above
def test_vieneu_synthesis_passes_seed_and_ignores_transcript(tmp_path, vieneu): ...
def test_vieneu_rejects_speed_option(): assert VIENEU_ADAPTER_SPEC.validate_options({"speed": "1"}) == {"speed": ["Unknown option"]}
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** with Task 7's provider tests — PASS.
- [ ] **Step 5: Commit** `feat(tts): VieNeu-TTS local adapter`.

---

### Task 11: Engine selection storage, migration and APIs

**Files:**
- Create: `engine/frameflow/db/migrations/0017_voice_engines.sql`, `engine/frameflow/media/localization/voice_engine.py`
- Modify: `engine/frameflow/domain/workflow.py`, `engine/frameflow/db/repositories/workflow.py`, `engine/frameflow/db/repositories/voice_tracks.py`, `engine/frameflow/api/schemas/workflow.py`, `engine/frameflow/api/routes/workflow.py`, `engine/frameflow/api/schemas/sources.py`, `engine/frameflow/services/source_view.py`
- Test: `tests/engine/test_voice_engine_selection.py` (new), `tests/engine/test_db_migrations.py`

**Interfaces:**
- Migration 0017:
  ```sql
  ALTER TABLE source_videos ADD COLUMN voice_engine TEXT
      CHECK (voice_engine IS NULL OR voice_engine IN ('f5', 'vizip', 'vieneu'));
  UPDATE source_videos SET voice_engine = 'f5';
  ALTER TABLE source_voice_tracks ADD COLUMN voice_engine TEXT;
  UPDATE source_voice_tracks SET voice_engine = 'f5';
  ALTER TABLE ai_voice_tracks ADD COLUMN voice_engine TEXT;
  UPDATE ai_voice_tracks SET voice_engine = 'f5';
  ALTER TABLE ai_runs ADD COLUMN voice_engine TEXT;
  ```
- `WorkflowSettings.voice_engine: VoiceEngineField = VoiceEngine.vizip` (old stored JSON without the key reads as `vizip`).
- Repository: `get_source_voice_engine(conn, source_id) -> VoiceEngine | None`; `set_source_voice_engine(tx, source_id, engine: VoiceEngine | None) -> None` (bumps `updated_at` and the batch revision like `set_workflow_blocked`); `effective_voice_engine(conn, source_id) -> VoiceEngine`. `VoiceTrackRef` gains `voice_engine: str | None`; `record_voice_track(tx, source_id, artifact_id, *, voice_engine: str | None)`.
- `media/localization/voice_engine.py`: `effective_localization_settings(conn, source: SourceVideo, *, engine: VoiceEngine | None = None) -> LocalizationSettings | None` (settings with `voice=apply_voice_engine(voice, engine or effective_voice_engine(...))`); `voice_engine_statuses(conn) -> list[VoiceEngineStatus]` where `VoiceEngineStatus(engine, label, provider_id, model_id, status: Literal["ready","not_installed","unavailable"], detail: str | None)` — uses the provider row + `AdapterSpec.availability`; missing row → `unavailable`, detail `"Provider <id> was removed in Settings → Providers"`; `LOCAL_MODEL_MISSING`/runtime missing → `not_installed`; platform/extra missing → `unavailable`.
- API: `GET /voice-engines` → `{"engines": [VoiceEngineStatus…]}` in `ENGINE_ORDER`; `PUT /sources/{source_id}/voice-engine` body `{"voice_engine": "vizip"|"f5"|"vieneu"|null}` → `{"voice_engine": …, "effective_voice_engine": …}` (project-scoped like the workflow route). Source summary/detail views gain `voice_engine` and `effective_voice_engine`.

- [ ] **Step 1: Write the failing tests**

```python
def test_migration_pins_existing_sources_to_f5(tmp_path): ...  # DB at 0016 with a source + voice track -> both 'f5'
def test_new_source_follows_settings_and_override_wins(app_db, make_source_video):
    s = make_source_video(); assert effective_voice_engine(conn, s.id) is VoiceEngine.vizip
    put_workflow_settings(tx, WorkflowSettings(voice_engine="vieneu")); assert effective_voice_engine(conn, s.id) is VoiceEngine.vieneu
    set_source_voice_engine(tx, s.id, VoiceEngine.f5); assert effective_voice_engine(conn, s.id) is VoiceEngine.f5
def test_effective_settings_replace_only_clone_providers(app_db, make_source_video): ...  # azure source unchanged
def test_voice_engine_api(api_client, project, project_headers, make_source_video):
    r = api_client.get("/voice-engines", headers=h).json()["engines"]
    assert [e["engine"] for e in r] == ["vizip", "f5", "vieneu"] and r[0]["status"] == "not_installed"
    assert api_client.put(f"/sources/{s.id}/voice-engine", json={"voice_engine": None}, headers=project_headers).json() == {"voice_engine": None, "effective_voice_engine": "vizip"}
    assert api_client.get(f".../sources/{s.id}", ...).json()["effective_voice_engine"] == "vizip"
def test_workflow_settings_default_engine_is_vizip(api_client): assert api_client.get("/settings/workflow").json()["voice_engine"] == "vizip"
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement**; regenerate OpenAPI + TS types. **Step 4: Run** new tests, `test_workflow_modes.py`, `test_db_migrations.py`, `test_api_sources.py` — PASS.
- [ ] **Step 5: Commit** `feat(workflow): voice engine setting, per-video override and status API`.

---

### Task 12: Effective engine in the TTS pipeline

**Files:**
- Modify: `engine/frameflow/domain/localization.py` (`LocalizationJobInput.voice_engine: VoiceEngineField | None = None`), `engine/frameflow/media/localization/jobs.py` (`create_tts_job` freezes `effective_voice_engine` into the input and the input snapshot hash), `media/localization/tts_handler.py` (`_resolve` uses `effective_localization_settings(conn, source, engine=inp.voice_engine)`; `record_voice_track(..., voice_engine=inp.voice_engine if clone)`; the deferred-shortening branch at the `"f5_local"` check uses `is_clone_adapter`), `media/localization/voice_deps.py`, `media/localization/requests.py`, `services/source_start.py` (`_check_voice_setup` uses effective settings and `is_clone_adapter`), `jobs/service.py` (resume path: `is_clone_adapter` for both configs and returns `None` when the frozen input engine differs from the current effective engine), `api/schemas/editor.py` (`VoiceTrackState.engine_changed: bool = False`), `services/editor/state.py`
- Test: `tests/engine/localization/test_voice_engine_pipeline.py` (new)

**Interfaces:**
- Consumes: Task 11 `effective_localization_settings`, `effective_voice_engine`, `record_voice_track(voice_engine=)`; Task 1 `is_clone_adapter`.
- Produces: every reader listed above sees `voice.provider == effective engine` for clone sources; `VoiceTrackState.engine_changed` is `True` when the source is a clone source, a `source_voice_tracks` row exists, its `voice_engine` is not null and differs from the effective engine.

- [ ] **Step 1: Write the failing tests** (FakeEngine runtimes for f5 and vizip installed via the existing localization fixtures):

```python
def test_old_f5_voice_stays_current_after_upgrade(...):   # source pinned 'f5', settings vizip -> check_voice_dependencies ready
def test_engine_change_makes_voice_missing_and_flags_editor(...):
    set_source_voice_engine(tx, s.id, VoiceEngine.vizip)
    assert check_voice_dependencies(conn, s.id).voice_track is None
    assert editor_dependencies(...).voice_track.engine_changed is True
def test_settings_change_affects_only_following_sources(...): ...  # override=f5 source unaffected
def test_running_tts_job_keeps_frozen_engine(...):
    job = new_tts_job(...)  # frozen vizip
    set_source_voice_engine(tx, s.id, VoiceEngine.f5); run_job(job)
    assert get_localization_run(conn, job.id)["voice_config"]["adapter"] == "vizip_local"
def test_uninstalled_engine_fails_tts_without_fallback(...):
    # vizip model missing, f5 installed -> job failed, error_code LOCAL_MODEL_MISSING,
    # error_detail == "ViZipVoice chưa được cài. Mở Models để cài", no f5 engine call logged
def test_start_requires_reference_for_every_clone_engine(...): ...  # vieneu engine, no reference -> DependenciesStale
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** the new file plus `tests/engine/localization` and `tests/engine/test_workflow_start.py`, `tests/engine/editor` — PASS.
- [ ] **Step 5: Commit** `feat(tts): use the effective voice engine in the pipeline`.

---

### Task 13: AI runs use the frozen engine; seed variants

**Files:**
- Modify: `engine/frameflow/ai/runs.py` (`_insert_run` stores `voice_engine=effective_voice_engine(...)`), `ai/media_bridge.py` (`synthesize`, `_ai_auto_voice_refusal`, utterance TTS raw key/request, `ai_voice_tracks` insert lists its columns and stores the run engine), `ai/setup_tools.py` (`select_voice_reference` passes `provider=run["voice_engine"]`), `services/ai_voice.py` (`current_ai_voice` returns `None` for a clone source whose track engine differs from the effective engine), `ai/schemas.py`, `ai/tools.py`, `ai/prompts.py`
- Test: `tests/engine/ai/test_voice_engines_ai.py` (new)

**Interfaces:**
- Consumes: Tasks 4, 11, 12.
- Produces:
  - `run_voice_engine(run: Mapping) -> VoiceEngine` — `run["voice_engine"]`, else (pre-0017 runs) the source's effective engine.
  - `SpeechUtterance.seed_variant: int = Field(default=0, ge=0, le=99)`; the `save_speech_plan` tool schema adds optional `"seed_variant": {"type": "integer", "minimum": 0, "maximum": 99}`; utterance TTS uses `raw_tts_key(..., seed_variant=u.get("seed_variant", 0))` and `TTSRequest(seed_variant=…)`.
  - `synthesize`: settings = `effective_localization_settings(conn, source, engine=run_voice_engine(run))`; if the engine's adapter availability is not available → return `{"status": "waiting_review", "issues": [{"type": "voice_engine_not_installed", "detail": not_installed_message(engine)}]}` (all AI modes).
  - `_ai_auto_voice_refusal`: accepts any clone provider; detail text `"AI auto speaks with the video's voice engine (<Label>) and a library voice only. Call list_voice_references, then select_voice_reference, before synthesize_utterances."`
  - `workflow_prompt(mode: str, voice_engine: VoiceEngine | None = None) -> str` appends `voice_engine_guidance(engine)`:
    - seedable engines: `"Voice engine for this video: <Label>. Never change it. If an utterance is misread, save the speech plan with that utterance's seed_variant increased by 1, then call synthesize_utterances for it."`
    - F5: `"Voice engine for this video: F5. Never change it. Re-synthesizing identical text returns the same audio; to fix a misread utterance, rephrase its spoken_text."`
    - `ai/tools.py` passes `run_voice_engine(run)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_ai_run_keeps_engine_frozen_at_start(...):   # start run (vizip), set override f5, synthesize -> payload voice_config adapter vizip_local
def test_select_voice_reference_uses_run_engine(...): assert result["voice"]["provider"] == "vizip"
def test_ai_auto_accepts_any_clone_engine_with_library_voice(...): ...
def test_ai_synthesis_pauses_when_engine_not_installed(...):
    assert synthesize(ctx, run)["issues"][0] == {"type": "voice_engine_not_installed", "detail": "ViZipVoice chưa được cài. Mở Models để cài"}
def test_seed_variant_produces_new_raw_audio_only_for_seedable_engines(...): ...  # vizip: new key; f5: same key
def test_prompt_mentions_seed_only_for_seedable_engines():
    assert "seed_variant" in workflow_prompt("ai_auto", VoiceEngine.vizip)
    assert "seed_variant" not in workflow_prompt("ai_auto", VoiceEngine.f5)
def test_engine_change_invalidates_ai_voice_track(...): assert current_ai_voice(conn, source=s, project_id=p) is None
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** new file plus `tests/engine/ai` — PASS.
- [ ] **Step 5: Commit** `feat(ai): AI runs use the frozen voice engine and seed variants`.

---

### Task 14: Settings → Workflow "Engine giọng"

**Files:**
- Modify: `apps/desktop/src/features/settings/WorkflowSection.tsx`, `apps/desktop/src/features/settings/api.ts`, `apps/desktop/src/features/settings/ProvidersSection.tsx`
- Test: `tests/ui/features/settings/workflow-settings.test.tsx`, `tests/ui/features/settings/providers.test.tsx`

**Interfaces:**
- Consumes: `GET /voice-engines`, `GET/PUT /settings/workflow` (`voice_engine`).
- Produces: `VOICE_ENGINES` query key and `getVoiceEngines(api)` in `features/settings/api.ts` (reused by Task 15). WorkflowSection: select labelled `Engine giọng` with options `ViZipVoice`, `F5`, `VieNeu-TTS` (values `vizip`/`f5`/`vieneu`); beside it the selected engine's status `Sẵn sàng` or `Chưa cài` (`not_installed`/`unavailable` both show `Chưa cài` plus `detail` as help text) and, when not ready, a link `Mở Models` to `/settings?section=models`. The PUT body always carries every `WorkflowSettings` field including `voice_engine`. ProvidersSection: the speed help text and the "install" link apply to `f5_local` and `vizip_local`; `vieneu_local` gets the install link too.

- [ ] **Step 1: Write the failing tests**

```tsx
it("shows engine status and saves the voice engine with the workflow", async () => {
  const api = settingsApi().on("GET", "/settings/workflow", { ...manual, voice_engine: "vizip" })
    .on("GET", "/voice-engines", { engines: [eng("vizip", "not_installed"), eng("f5", "ready"), eng("vieneu", "not_installed")] })
    .on("PUT", "/settings/workflow", { ...manual, voice_engine: "f5" });
  // open Workflow; expect "Chưa cài" and link "Mở Models"; select "F5" in "Engine giọng" -> "Sẵn sàng"
  // Save workflow -> PUT body toEqual({ ...manual, voice_engine: "f5" })
});
```

Update the existing workflow test fixtures to include `voice_engine` and assert the PUT body keeps it.

- [ ] **Step 2: Run** vitest on the two files — FAIL. **Step 3: Implement.** **Step 4: Run** the UI suite and `tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(desktop): voice engine in Settings → Workflow`.

---

### Task 15: Video Setup engine picker and Editor notice

**Files:**
- Modify: `apps/desktop/src/features/sources/VideoSetupPage.tsx`, `apps/desktop/src/features/sources/api.ts` (or the file holding `putSourceWorkflow`), `apps/desktop/src/features/editor/ApproximationNotice.tsx`
- Test: `tests/ui/features/sources/video-setup.test.tsx`, `tests/ui/features/sources/video-setup-modes.test.tsx`, `tests/ui/features/editor/preview-components.test.tsx`

**Interfaces:**
- Consumes: source detail `voice_engine`/`effective_voice_engine`; `PUT /sources/{id}/voice-engine`; Task 14 `getVoiceEngines`.
- Produces: `putSourceVoiceEngine(api, projectId, sourceId, engine: VoiceEngine | null)`; `CLONE_PROVIDERS = ["vizip", "f5", "vieneu"]`. In the Voice panel, for clone sources (`CLONE_PROVIDERS.includes(voice.provider)` or no voice yet) the `Voice provider` select is replaced by a select labelled `Engine giọng` with options `Theo Settings (<Label of the Settings engine>)` (value `""` → `null`), `ViZipVoice`, `F5`, `VieNeu-TTS`, plus the status text/link as in Task 14; shown in all three modes. Non-clone sources (e.g. Azure) keep the old `Voice provider` select and no engine select. The choice joins the route draft and is sent by `Save setup` only when changed. `localVoice` / `referenceMissing` use `CLONE_PROVIDERS` instead of `"f5"`/`f5_local`. ApproximationNotice shows `Voice cần gen lại` when `voice_track.engine_changed`.

- [ ] **Step 1: Write the failing tests**

```tsx
it("overrides the voice engine per video and saves it with Save setup", async () => {
  // detail { voice_engine: null, effective_voice_engine: "vizip" }, settings voice_engine vizip
  // select "Engine giọng" shows "Theo Settings (ViZipVoice)"; choose "VieNeu-TTS"; click "Save setup"
  // expect PUT /sources/s1/voice-engine body { voice_engine: "vieneu" }
});
it("shows the engine picker in AI auto mode too", ...);
it("keeps the provider select for an Azure voice", ...);
it("tells the user the voice needs regenerating after an engine change", ...); // engine_changed -> "Voice cần gen lại"
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** the UI suite and `tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(desktop): per-video voice engine and regenerate notice`.

---

### Task 16: Build, install and live check (controller)

**Files:** none new; release build of the existing app.

- [ ] **Step 1: Full verification.** Engine tests, packaging tests, `ruff check engine tests/engine`, `mypy`, UI vitest, `tsc --noEmit`, `make api-types-check`. All green.
- [ ] **Step 2: Build.** Full bundle (`make bundle`, which now also copies `runtime/isolated/vieneu.lock.txt` and re-exports `tts-local.lock.txt` with `lhotse`/`soe-vinorm`), or for the running app: engine wheel per the "engine-only rebuild" recipe (`uv build --wheel …`, `uv pip install --python <app>/Contents/Resources/runtime/python/bin/python3 --no-deps --reinstall <wheel>`), copy `packaging/isolated/vieneu.lock.txt` to `<app>/Contents/Resources/runtime/isolated/`, copy the regenerated `tts-local.lock.txt` to `<app>/Contents/Resources/runtime/optional/`, UI rebuild (`vite build`, `cargo build --release --target aarch64-apple-darwin --features tauri/custom-protocol`, copy the binary), then `codesign --force --deep --sign - <app>`.
- [ ] **Step 3: Live check notes for the controller** (disk has ~7 GB free; install one model at a time and watch free space):
  1. First launch after upgrade: `runtime-packages` gains `lhotse`, `soe_vinorm` (and their deps) without torch being reinstalled (check `*.dist-info` mtimes); F5 still synthesizes an existing video's voice without "Voice cần gen lại".
  2. Settings → Workflow: `Engine giọng` = ViZipVoice, status `Chưa cài`, `Mở Models` opens Models. Models: install ViZipVoice (≈305 MB incl. vocos + vinorm); the preflight refuses when free space < size + 1 GB. After install: `Sẵn sàng`.
  3. New video, Manual: Setup shows `Theo Settings (ViZipVoice)`; run TTS; logs show `vizip:` lease, ~3.5 s/sentence on MPS, 24 kHz raw voice; no network access during synthesis (soe-vinorm loads from `vinorm/`).
  4. Switch that video to F5 in Setup: Editor shows `Voice cần gen lại`; regenerate works with F5.
  5. Models → VieNeu-TTS: libraries install into `~/Library/Application Support/app.frameflow.desktop/runtimes/vieneu` (≈700 MB budget), then ≈637 MB of model files. Kill the network mid-install once: Models shows the error, `runtimes/.vieneu-staging` is gone, retry succeeds. Run TTS with VieNeu: `ps` shows `python3 -I -S -B …vieneu_worker.py`; ~0.6 s/sentence; 48 kHz raw; the worker exits when the lease is released. Confirm `vieneu==3.9.0` honors `onnx_dir` and the patched codec `_fetch` (no HF cache directory created under `~/.cache/huggingface`).
  6. AI auto with an engine not installed: the run pauses with `ViZipVoice chưa được cài. Mở Models để cài`; after installing and resuming it continues with the same engine. Change Settings mid-run: the run keeps its engine.
  7. Uninstall-free check of anti-goals: Whisper extraction and separation still run after the upgrade.
- [ ] **Step 4: Commit** any build-script fixes found during the check (`fix(packaging): …`).
