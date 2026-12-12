# FrameFlow Phase 1 — M4 Translation and TTS Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Translate a source's active Chinese segments to Vietnamese through one structured-output LLM adapter and generate fitted per-segment Vietnamese voice plus an assembled source-time voice track through one TTS adapter, with every paid call recorded in M1's provider-request ledger under the spend cap, and every result attached only through the attempt fence and content-hash checks.

**Architecture:** Provider-neutral `Translator` and `TTSProvider` protocols live in `frameflow/providers/`; adapters are built from a `ProviderRegistry` using non-secret provider settings (SQLite) and provider keys held in M2's keychain wrapper (`AppContext.keystore`, name `provider:{provider_id}`). Every network call goes through `run_provider_call`, which reserves spend and persists `prepared` → `sent` in committed transactions before transmission, and classifies failures with a phase-recording httpx transport (before first byte → `not_sent`, otherwise → `outcome_unknown`). Pure modules in `frameflow/media/localization/` plan translation chunks, cache keys, fitting and context invalidation; the `translate` and `tts` job handlers (M2's handler contract) orchestrate them, write files outside transactions and promote results with `check_attempt_fence` + `attach_segment_result`. M4 owns the per-source current voice-track pointer (`source_voice_tracks`, canonical R8) that M5 and M7 read.

**Tech Stack:** Python 3.12, Pydantic v2, sqlite3 (M1 `Database`), httpx (transport-level phase detection), keyring, the Anthropic Python SDK for the default translation candidate, FFmpeg `atempo` for time-stretching, stdlib `wave` for padding and assembly, pytest with M1/M2 fixtures and fake providers.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md` (canonical: "Domain model and database contract" — Segment, VoiceArtifact, ProviderRequest, SpendLimit; "Job state machine" provider paragraphs; "Geometry, timing and invalidation" translation budget, TTS fitting, invalidation and context rules; "Contract amendments", "Job handler contract", "API route ownership", "Cross-milestone reconciliation" R1, R3, R5, R8–R10, R12, R13; Task 6). Also consumed: M2 `frameflow/security/keystore.py` (`KeyStore`, `AppContext.keystore`, fixture `keystore`), M2 `frameflow/media/tools.py` (`FfmpegTools`, `resolve_ffmpeg_tools`), M2 `tests/engine/jobs_fakes.py::FakeJobContext`, M3 `db/repositories/job_inputs.py` (`set_job_input`, `get_job_input`) and M3's `FFMPEG_UNAVAILABLE` code. Interfaces consumed verbatim from `docs/superpowers/plans/2026-12-11-phase-1-m1-foundation.md` → "Shared interfaces for later milestones". Provider choice comes from Task 0 (`docs/superpowers/plans/2026-12-11-phase-1-feasibility.md`, Task 4); this plan names default candidates and keeps them behind the protocols.

**Milestone mapping:** canonical Task 6 → M4 Tasks 1–11.

## Global Constraints

- Python 3.12; engine tests run with `uv run pytest …` from the repository root; outbound network blocked except 127.0.0.1/::1 (M1 pytest config). No test calls a real provider, reads the real OS keychain or downloads anything.
- Media positions and durations are integer milliseconds in source time; timestamps via `tx.now_iso` (`YYYY-MM-DDTHH:MM:SS.fffZ`).
- Cache identity is the hash of the complete semantic request: segment text, exact context, glossary, length budget, provider/model, target language, prompt revision (translation); translated text, voice, provider/model and provider configuration (raw TTS); raw-audio hash, slot start/end, borrowed gap end and fitting configuration (fitted audio).
- A request whose outcome is unknown after it was sent is never resent automatically. `sent` is persisted and committed immediately before the request is handed to the HTTP client. DNS/connect/TLS failure before the first request byte → `not_sent` (reservation released); any later failure, or an unclassifiable one → `outcome_unknown`. A provider error response → `failed` (reservation kept). Do not claim exactly-once billing.
- Spend: refusal before any row (`SPEND_PRICE_UNKNOWN`, `SPEND_LIMIT_UNSET`, `SPEND_CAP_REACHED`) inserts no ProviderRequest; the job ends `waiting_review` with that code.
- Translation context N = 2 adjacent segments each side; default speaking rate 4.5 Vietnamese syllables per second; translation length budget is a heuristic, never a guarantee.
- Fitting order: (1) silence-pad; (2) speed-up ≤ `max_speed` (default 1.2, range 1.0–1.5); (3) if `allow_gap_borrow`, extend the voice up to `next.start_ms − 150` ms (or source end), never overlapping the next voice; (4) if `auto_shorten`, one shorter re-translation, regenerate TTS, refit; shortened text is `needs_review`. Remaining overflow → segment `needs_review`, render blocked. No silent truncation, no dropped text.
- Results promote only after `check_attempt_fence` and a content-hash check, in one transaction with no file I/O inside; otherwise they stay as cache artifacts.
- Logs, API responses and job errors never contain provider keys or raw provider response bodies; every key read from the keychain is passed to `register_secret`.
- A retry never overwrites an artifact; each attempt writes under `P/work/<job-id>/attempt-<n>/`.
- Route handlers are sync `def`, declare `responses=ERROR_RESPONSES`, and use `ProjectDep`; cross-project IDs → 404 `NOT_FOUND`.

## Review Focus

1. **Connection lost after the request left the machine, or the sidecar dies after the response arrived but before it was persisted** — the user expects no second charge without consent: the request must end `outcome_unknown`, the job `waiting_review/PROVIDER_OUTCOME_UNKNOWN`, and the provider must not be called again until an acknowledged retry. Pinned by `test_response_received_then_crash_before_commit_is_outcome_unknown_and_not_resent` (Task 7) and `test_failure_after_first_byte_is_outcome_unknown` (Task 3).
2. **LLM answer that reorders, drops, duplicates or invents segment IDs (or wraps JSON in prose)** — no translation may land on the wrong cue: the whole chunk is rejected and nothing from it is attached. Pinned by `test_reordered_response_rejects_chunk_and_attaches_nothing` (Task 7).
3. **User edits a cue while its translation or voice is being generated** — the edit must win: the late result is kept only as a cache entry, never written over the edited row. Pinned by `test_translation_for_segment_edited_mid_flight_is_cache_only` (Task 7) and `test_voice_for_segment_edited_mid_flight_is_not_recorded` (Task 10).
4. **Long Vietnamese audio for a short cue followed closely by the next cue** — voices must never overlap or be cut off: gap borrow stops 150 ms before the next start, overflow is reported, and the assembled track has disjoint voice intervals of full length. Pinned by `test_gap_borrow_never_reaches_next_voice` (Task 8) and `test_assembled_track_places_each_voice_at_its_start_without_overlap` (Task 8).
5. **Provider key leaking** through GET settings, error bodies, job error details or logs after the user pastes it — must never appear. Pinned by `test_provider_key_never_in_responses_or_logs` (Task 4).

---

## File Structure

Paths are relative to `/Users/buibatruong/Documents/Projects/frame-flow`.

**Shared-contract modifications (Task 1)**
- Modify `engine/frameflow/errors.py` — add ErrorCodes listed in "Additions to shared contract".
- Modify `engine/frameflow/domain/preset.py` — `TranslationProfile.speaking_rate_sps`.
- Modify `engine/frameflow/domain/artifact.py` — `VoiceArtifact.overflow_ms`, `VoiceArtifact.fit`.
- Create `engine/frameflow/domain/localization.py` — `ProviderRole`, `ProviderConfig`, `SegmentRef`, `LocalizationJobInput` (stored in M3's `jobs.input_json`).
- Create `engine/frameflow/domain/voice_track.py` — `VoiceTrackRef`, `voice_track_config_hash`.
- Create `engine/frameflow/db/migrations/0006_localization.sql` — `SCHEMA_VERSION = 6` (R13: 0004 M2, 0005 M3).
- Create `engine/frameflow/db/repositories/localization.py` — provider settings, translation cache, producer-keyed artifact lookup, voice artifact lookup, segment currency check.
- Create `engine/frameflow/db/repositories/voice_tracks.py` — `record_voice_track`, `mark_voice_track_stale`, `get_voice_track`.
- Modify `pyproject.toml` — base dependency `anthropic` (default translation candidate; replaced if Task 0 picks another LLM). `httpx` and `keyring` are already added by M2.

**Providers (`engine/frameflow/providers/`)**
- `__init__.py`
- `base.py` — protocols, request/response models, capabilities.
- `errors.py` — typed provider exceptions (FrameFlowError subclasses).
- `http.py` — `TransportPhase`, `TransportFailure`, `PhaseRecordingTransport`, `classify_transport_exception`, `make_http_client`.
- `ledger.py` — `run_provider_call`, `provider_response_commit`, `record_provider_success`, `record_provider_failure`, `idempotency_key_for`.
- `registry.py` — `AdapterSpec`, `ProviderRegistry`, `default_registry()`.
- `runtime.py` — `LocalizationRuntime`, `configure_localization_runtime`, `current_localization_runtime`, `provider_key_name`, `build_translator`, `build_tts`. Provider keys go through M2's `KeyStore`; M4 defines no keychain wrapper (R10).
- `translation_anthropic.py` — default translation candidate (`AnthropicTranslator`).
- `tts_azure.py` — default TTS candidate (`AzureTTS`).

**Localization logic (`engine/frameflow/media/localization/`)**
- `__init__.py`
- `budget.py` — syllable count, length budget, shortened budget.
- `translation.py` — prompt revisions, glossary filter, chunk planning, response validation.
- `context.py` — `compute_context_stale_ids`.
- `fitting.py` — `plan_fit`, `borrow_limit_for`, `raw_tts_key`, `fit_key`.
- `wav.py` — canonical WAV checks, pad/trim, assembly.
- `audio.py` — `AudioOps`, `FfmpegAudioOps` (built from M2's `FfmpegTools`; no second FFmpeg resolver, R1).
- `voice_deps.py` — `VoiceDependencyReport`, `check_voice_dependencies`.
- `translate_handler.py`, `tts_handler.py` — job handlers.
- `jobs.py` — `create_translate_job`, `create_tts_job`, `install_localization` (startup hook, handler registration).

**API**
- Create `engine/frameflow/api/schemas/localization.py` — request/response models.
- Modify `engine/frameflow/api/routes/settings.py` — provider routes (M2 adds source-credential routes to the same module).
- Modify `engine/frameflow/api/routes/localization.py` — translate and voice routes.
- Modify `engine/frameflow/api/app.py` — append `install_localization` to `STARTUP_HOOKS`.

**Tests (`tests/engine/localization/`)**
- `__init__.py`, `conftest.py` (fixtures below), `fakes.py` (`FakeTranslator`, `FakeTTS`, `FakeAudioOps`, `ScriptedFailure`).
- `test_localization_repo.py`, `test_voice_tracks.py`, `test_provider_http.py`, `test_provider_ledger.py`, `test_provider_settings_api.py`, `test_translation_core.py`, `test_translation_adapter.py`, `test_translate_handler.py`, `test_tts_fitting.py`, `test_tts_adapter.py`, `test_tts_handler.py`, `test_api_localization.py`.

Test fixtures in `tests/engine/localization/conftest.py` (built on M1's `app_db`, `project`, `project_root`, `make_source_video`, `make_artifact`, `frozen_clock`, `api_client`, `project_headers`, `app_data_dir`, M2's `keystore` fixture (`MemoryKeyStore`, already passed into `app_context`) and M2's `tests/engine/jobs_fakes.py::FakeJobContext`):

| Fixture | Yields |
|---|---|
| `fake_translator` | `FakeTranslator()` — default output `"VI:" + source_text`; scriptable per call (responses, raised exceptions, side effects) and records calls with idempotency keys |
| `fake_tts` | `FakeTTS(ms_per_syllable=200)` — returns canonical WAV whose length is `syllables × 200 ms`; scriptable and recording |
| `fake_audio` | `FakeAudioOps()` — `normalize` copies canonical WAV; `time_stretch` resamples by index mapping to `round(frames / speed)` frames |
| `localization_runtime` (autouse) | configures `LocalizationRuntime(registry with adapters "fake_llm"/"fake_tts", keystore=keystore, audio=fake_audio)`, registers handlers, resets to `None` at teardown |
| `configured_providers` | provider settings `llm-test` (translation, `fake_llm`) and `tts-test` (tts, `fake_tts`), `SpendLimit(unit_price=1.0, daily_cap=1000.0)` each, keys present |
| `localized_source` | `(cues: list[tuple[int, int, str]], *, duration_ms=60000, fitting=FittingOptions(), glossary={}) -> tuple[SourceVideo, list[Segment]]` — active extraction, segments in order, `localization_settings` pointing at `llm-test` / `tts-test` / voice `vi-test-1` |
| `run_job` | `(job_id: str) -> HandlerOutcome` — enqueues if `created`, then `ctx = FakeJobContext.start(app_db, job_id, app_data_dir=app_data_dir)` (starts the attempt and creates `work_dir`), calls `get_handler(job.kind)(ctx)` |
| `finish_like_worker` | `(job_id, outcome) -> Job` — applies the outcome with `transition_job` exactly as M5's `apply_result` does: attempt_state uses R26/M5 `apply_result`: `outcome_unknown` for `waiting_review/PROVIDER_OUTCOME_UNKNOWN`; `failed` for the three `SPEND_*` refusals; `completed` for every other `waiting_review` (including `TTS_OVERFLOW`); completed/failed/cancelled outcomes map to their like-named attempt states. Before M5 exists this fixture implements that exact table; M5 adds a parity test against its production `apply_result` |

---

## Additions to shared contract

- **ErrorCode** (`frameflow/errors.py`; per R12 each code is defined once by its earliest milestone — M4 defines the `PROVIDER_*`, `TRANSLATION_*` and `TTS_*` codes below and reuses M3's `FFMPEG_UNAVAILABLE` (503) for a missing FFmpeg instead of adding its own; if an earlier milestone already defines any of these values, reuse it with the same status): `PROVIDER_NOT_CONFIGURED` (409 at enqueue; job error), `PROVIDER_UNREACHABLE` (job error, retryable: request provably never transmitted), `PROVIDER_RATE_LIMITED` (job error, retryable), `PROVIDER_AUTH_FAILED` (job error), `PROVIDER_REQUEST_FAILED` (job error, other provider error responses), `TRANSLATION_RESPONSE_INVALID` (job error), `TTS_AUDIO_INVALID` (job error), `TTS_OVERFLOW` (job `waiting_review` code; render blocked).
- **Domain fields:** `TranslationProfile.speaking_rate_sps: float = 4.5` (2.0–8.0); `VoiceArtifact.overflow_ms: int = 0`, `VoiceArtifact.fit: dict[str, object] | None = None`. Both defaulted, so frozen presets and existing rows still parse.
- **Migration `0006_localization.sql`**, `SCHEMA_VERSION = 6` (R13; runs after M2's 0004 and M3's 0005):
  - `provider_settings(provider_id TEXT PRIMARY KEY CHECK (provider_id GLOB '[a-z0-9]*'), role TEXT NOT NULL CHECK (role IN ('translation','tts')), adapter TEXT NOT NULL, model TEXT, options_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL)`.
  - `translation_cache(request_hash TEXT NOT NULL, segment_id TEXT NOT NULL, translated_text TEXT NOT NULL, provider_request_id TEXT, artifact_id TEXT REFERENCES artifacts(id), created_at TEXT NOT NULL, PRIMARY KEY (request_hash, segment_id))`.
  - `source_voice_tracks(source_video_id TEXT PRIMARY KEY REFERENCES source_videos(id), artifact_id TEXT NOT NULL REFERENCES artifacts(id), stale INTEGER NOT NULL CHECK (stale IN (0,1)), updated_at TEXT NOT NULL)` — the table M7 specified, now owned by M4 (R8).
  - No job-input table: translate/tts jobs store `LocalizationJobInput` in M3's `jobs.input_json` through `set_job_input` / `get_job_input` (R3).
  - `ALTER TABLE voice_artifacts ADD COLUMN overflow_ms INTEGER NOT NULL DEFAULT 0 CHECK (overflow_ms >= 0)`; `ADD COLUMN fit_json TEXT`.
  - `CREATE INDEX artifacts_producer ON artifacts(project_id, producer_step, producer_config_hash, status)`.
  - `CREATE INDEX voice_artifacts_keys ON voice_artifacts(segment_id, input_hash, config_hash)`.
  - `localization_runs(job_id TEXT PRIMARY KEY REFERENCES jobs(id), resolved_json TEXT NOT NULL, resolved_hash TEXT NOT NULL, created_at TEXT NOT NULL)` freezes resolved targets and semantic request bodies on the first attempt without mutating `jobs.input_json` or its hash. Retries read this same record, including failed chunks; never reselect only pending/stale rows.
  - `localization_promotions(job_id TEXT NOT NULL REFERENCES jobs(id), result_key TEXT NOT NULL, outcome_json TEXT NOT NULL, promoted_at TEXT NOT NULL, PRIMARY KEY(job_id,result_key))` records a chunk attachment or complete TTS outcome in the same transaction as promotion. Retry reuses that durable outcome, never reattaches a committed chunk. `result_key` is the translation request hash or the complete frozen TTS dependency hash; JSON stores affected IDs, attached/skipped IDs and serialized HandlerOutcome as applicable.
- **Artifact producer steps** (`Artifact.producer_step`): `translate` (kind `translation`), `tts_raw` and `tts_fit` (kind `voice`), `voice_track` (kind `voice_track`). `producer_config_hash` is the cache key of the respective step; for `voice_track` it is `voice_track_config_hash(segments, voices)` (R8, the definition M5 specified).
- **Voice tracks (R8, moved from M5/M7 to M4):**

```python
# frameflow/domain/voice_track.py
class VoiceTrackRef(DomainModel):
    source_video_id: UUIDStr; artifact_id: UUIDStr; stale: bool; updated_at: UtcTimestamp
def voice_track_config_hash(segments: Sequence[Segment], voices: Sequence[VoiceArtifact]) -> str
    # sha256_json(sorted([seg.id, seg.start_ms, seg.end_ms, va.artifact_id] for each voice-enabled segment
    #             and its VoiceArtifact (matched by segment_id))); disabled segments ignored; KeyError if a voice-enabled segment has no voice
# frameflow/db/repositories/voice_tracks.py
def record_voice_track(tx: Transaction, source_video_id: str, artifact_id: str) -> VoiceTrackRef   # upsert, stale = 0, updated_at = tx.now_iso
def mark_voice_track_stale(tx: Transaction, source_video_id: str) -> None                          # no-op without a row
def get_voice_track(conn: sqlite3.Connection, source_video_id: str) -> VoiceTrackRef | None
```

  M4 promotes every assembled (or cache-reused) `voice_track` artifact and calls `record_voice_track` in the same transaction; M7's editor save calls `mark_voice_track_stale`; M5 pins the track whose `producer_config_hash` matches.
- **Job inputs (R3):** `create_translate_job` / `create_tts_job` call `set_job_input(tx, job.id, LocalizationJobInput(...).model_dump(mode="json"))`; handlers read `LocalizationJobInput.model_validate(get_job_input(conn, job.id))`.
- **Provider keys (R10):** `AppContext.keystore` (`KeyStore.get/set/delete(name)`), name `provider_key_name(provider_id) == f"provider:{provider_id}"`; M4 calls `register_secret` on every value it reads or writes.
- **Provider identity:** `SpendLimit.provider`, `ProviderRequest.provider`, `VoiceSettings.provider` and `TranslationProfile.provider` all hold a `provider_settings.provider_id`.
- **Job outcome mapping (matches M5's `apply_result`):** `HandlerOutcome("waiting_review", PROVIDER_OUTCOME_UNKNOWN)` closes the attempt `outcome_unknown`; `waiting_review` with `SPEND_CAP_REACHED`, `SPEND_PRICE_UNKNOWN` or `SPEND_LIMIT_UNSET` closes it `failed`; every other `waiting_review` (including `TTS_OVERFLOW`) closes it `completed` while the job stays `waiting_review` (R26). A handler that raises `AttemptFenceRejected` was superseded; M5's `apply_result` already ignores outcomes for a non-active attempt.

---

## Task 1: Contract additions and localization repository

**Files:**
- Modify: `engine/frameflow/errors.py`, `engine/frameflow/domain/preset.py`, `engine/frameflow/domain/artifact.py`, `engine/frameflow/db/rows.py` (map new columns), `engine/frameflow/db/repositories/voice.py` (persist new columns), `engine/frameflow/db/migrate.py` (`SCHEMA_VERSION`), `pyproject.toml`
- Create: `engine/frameflow/domain/localization.py`, `engine/frameflow/domain/voice_track.py`, `engine/frameflow/db/migrations/0006_localization.sql`, `engine/frameflow/db/repositories/localization.py`, `engine/frameflow/db/repositories/voice_tracks.py`
- Create: `tests/engine/localization/__init__.py`, `tests/engine/localization/conftest.py` (fixtures `localized_source`, `configured_providers` only for now)
- Test: `tests/engine/localization/test_localization_repo.py`, `tests/engine/localization/test_voice_tracks.py`

**Interfaces:**
- Consumes: `Database`, `Transaction`, `DomainModel`, `insert_artifact`, `insert_voice_artifact`, `get_segment`, `get_source_video`, `list_jobs`, `segment_content_hash`, `sha256_json`; M3 `set_job_input`, `get_job_input` (the `jobs.input_json` column from migration 0005).
- Produces:

```python
# domain/localization.py
class ProviderRole(StrEnum): translation = "translation"; tts = "tts"
class ProviderConfig(DomainModel):
    provider_id: str; role: ProviderRoleField; adapter: str; model: str | None
    options: dict[str, str]; updated_at: UtcTimestamp
class SegmentRef(DomainModel): segment_id: UUIDStr; content_hash: Sha256Hex
class LocalizationJobInput(DomainModel):      # persisted via M3 set_job_input / get_job_input, never a table of its own
    kind: Literal["translate", "tts"]; source_video_id: UUIDStr
    scope: Literal["explicit", "auto"]; segment_refs: list[SegmentRef]   # empty with scope="auto"
# domain/voice_track.py and db/repositories/voice_tracks.py: VoiceTrackRef, voice_track_config_hash,
#   record_voice_track, mark_voice_track_stale, get_voice_track — exact signatures in "Additions to shared contract"
# db/repositories/localization.py
def list_provider_configs(conn) -> list[ProviderConfig]
def get_provider_config(conn, provider_id: str) -> ProviderConfig | None
def replace_provider_configs(tx, configs: Sequence[ProviderConfig]) -> list[str]     # returns removed provider_ids
def delete_spend_limit(tx, provider: str) -> None
def put_translation_cache(tx, request_hash: str, results: Mapping[str, str], *,
                          provider_request_id: str | None, artifact_id: str | None) -> None
def get_translation_cache(conn, request_hash: str) -> dict[str, str]
def find_ready_artifact(conn, project_id: str, *, producer_step: str, producer_config_hash: str) -> Artifact | None  # newest ready
def find_voice_artifact(conn, *, segment_id: str, input_hash: str, config_hash: str) -> VoiceArtifact | None   # newest
def get_or_create_localization_run(tx, *, job_id: str, resolved: dict[str, object]) -> dict[str, object]
    # attempt-fenced caller; insert-once, canonical hash; existing row wins, never rewrite on retry
def get_localization_promotion(conn, *, job_id: str, result_key: str) -> dict[str, object] | None
def put_localization_promotion(tx, *, job_id: str, result_key: str, outcome: dict[str, object]) -> None
    # same tx as result attachment/current-track pointer; insert once, identical retry reuse only
def segment_is_current(conn, segment_id: str, expected_content_hash: str) -> bool
    # exists, deleted_at IS NULL, extraction_id == source.active_extraction_id, content_hash equal
def find_outcome_unknown_job(conn, source_video_id: str, kind: JobKind) -> Job | None
    # join provider_requests -> job_attempts -> jobs; any unresolved sent/outcome_unknown with acknowledged_at IS NULL
    # for this source/kind, regardless of job state (including cancelled/failed); not Job.error_code alone
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_localization_repo.py
def test_migration_creates_localization_tables(app_db):
    names = {r[0] for r in app_db.connection().execute("SELECT name FROM sqlite_master")}
    assert {"provider_settings", "translation_cache", "source_voice_tracks",
            "artifacts_producer", "voice_artifacts_keys", "localization_runs", "localization_promotions"} <= names
    assert "localization_job_inputs" not in names
    assert app_db.connection().execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION  # R25; historical target-6 tests migrate explicitly to target=6

def test_new_error_codes_exist():
    for c in ["PROVIDER_NOT_CONFIGURED", "PROVIDER_UNREACHABLE", "PROVIDER_RATE_LIMITED", "PROVIDER_AUTH_FAILED",
              "PROVIDER_REQUEST_FAILED", "TRANSLATION_RESPONSE_INVALID", "TTS_AUDIO_INVALID", "TTS_OVERFLOW"]:
        assert ErrorCode(c) == c

def test_translation_profile_speaking_rate_defaults_and_bounds():
    p = TranslationProfile(provider="llm-test", model="m", prompt_revision=1, glossary={})
    assert p.speaking_rate_sps == 4.5
    with pytest.raises(ValidationError): TranslationProfile(provider="x", model="m", prompt_revision=1, glossary={}, speaking_rate_sps=1.5)

def test_frozen_preset_without_speaking_rate_still_parses(make_preset): ...   # applied_preset JSON lacking the key -> 4.5

def test_voice_artifact_overflow_round_trips(app_db, localized_source, make_artifact):
    # insert VoiceArtifact(status="failed", overflow_ms=67, fit={"kind": "overflow"}) -> list_voice_artifacts returns same values

def test_replace_provider_configs_returns_removed_ids(app_db): ...   # [a,b] then [b] -> ["a"]; get_provider_config("a") is None
def test_translation_cache_round_trip_and_idempotent_put(app_db): ... # put twice same key -> no IntegrityError; get returns mapping
def test_localization_job_input_round_trips_through_jobs_input_json(app_db, make_job):
    job = make_job(kind="translate"); inp = LocalizationJobInput(kind="translate", source_video_id=SRC, scope="auto", segment_refs=[])
    with app_db.transaction() as tx: set_job_input(tx, job.id, inp.model_dump(mode="json"))
    assert LocalizationJobInput.model_validate(get_job_input(app_db.connection(), job.id)) == inp
def test_find_ready_artifact_ignores_stale_and_other_projects(app_db, make_artifact, make_project): ...
def test_segment_is_current_false_for_tombstoned_inactive_or_changed_hash(app_db, localized_source): ...
def test_find_outcome_unknown_job_joins_unacknowledged_sent_unknown_in_any_job_state(app_db, make_job): ...
```

```python
# tests/engine/localization/test_voice_tracks.py
def test_record_then_mark_stale_then_record_clears(app_db, localized_source, make_artifact):
    s, _ = localized_source([(0, 1000, "一")])
    a1 = make_artifact(kind="voice_track", rel_path="work/j/attempt-1/voice-track.wav", content=b"1", source_video_id=s.id)
    with app_db.transaction() as tx: ref = record_voice_track(tx, s.id, a1.id)
    assert ref.stale is False and get_voice_track(app_db.connection(), s.id).artifact_id == a1.id
    with app_db.transaction() as tx: mark_voice_track_stale(tx, s.id)
    assert get_voice_track(app_db.connection(), s.id).stale is True
    a2 = make_artifact(kind="voice_track", rel_path="work/j/attempt-2/voice-track.wav", content=b"2", source_video_id=s.id)
    with app_db.transaction() as tx: record_voice_track(tx, s.id, a2.id)
    assert (lambda r: (r.artifact_id, r.stale))(get_voice_track(app_db.connection(), s.id)) == (a2.id, False)
def test_mark_stale_without_row_is_noop(app_db, localized_source):
    s, _ = localized_source([(0, 1000, "一")])
    with app_db.transaction() as tx: mark_voice_track_stale(tx, s.id)
    assert get_voice_track(app_db.connection(), s.id) is None
def test_source_voice_tracks_columns(app_db):
    cols = {r[1] for r in app_db.connection().execute("PRAGMA table_info(source_voice_tracks)")}
    assert cols == {"source_video_id", "artifact_id", "stale", "updated_at"}
def test_voice_track_config_hash_ignores_disabled_segments_and_tracks_timing(localized_source, app_db):
    # segs a (voice), b (voice_enabled=False): hash unchanged when b's text/timing change or b has no voice;
    # changes when a.end_ms changes or a's VoiceArtifact.artifact_id changes; independent of input order
def test_voice_track_config_hash_requires_voice_for_enabled_segment(...): ...   # missing VoiceArtifact for a voice-enabled seg -> KeyError
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_localization_repo.py tests/engine/localization/test_voice_tracks.py -v`
Expected: FAIL — `ImportError` for `frameflow.domain.localization` / `frameflow.db.repositories.voice_tracks`, missing tables.

- [ ] **Step 3: Implement** the migration (exact DDL in "Additions to shared contract"; `SCHEMA_VERSION = 6`), the model fields, row mapping and repository functions, `VoiceTrackRef`, `voice_track_config_hash` and the three voice-track functions. `put_translation_cache` uses `INSERT OR IGNORE`. `find_ready_artifact` orders by `created_at DESC, id DESC`. `record_voice_track` is `INSERT … ON CONFLICT(source_video_id) DO UPDATE SET artifact_id, stale = 0, updated_at`. Add `anthropic` to base dependencies and re-lock with `uv lock`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_localization_repo.py tests/engine/localization/test_voice_tracks.py tests/engine/test_db_migrations.py tests/engine/test_domain_models.py -v`
Expected: all passed (M1 migration tests still pass on the higher `SCHEMA_VERSION`).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow pyproject.toml uv.lock tests/engine/localization
git commit -m "feat(localization): add provider settings, translation cache and voice-track pointer"
```

---

## Task 2: Provider protocols, typed errors and the phase-reporting HTTP wrapper

**Files:**
- Create: `engine/frameflow/providers/__init__.py`, `base.py`, `errors.py`, `http.py`
- Test: `tests/engine/localization/test_provider_http.py`

**Interfaces:**
- Consumes: `FrameFlowError`, `ErrorCode`, `DomainModel`.
- Produces:

```python
# providers/base.py
class GlossaryEntry(DomainModel): source: str; target: str
class ContextLine(DomainModel): source_text: str
class TranslationItem(DomainModel):
    segment_id: UUIDStr; source_text: str; target_syllables: int   # >= 1
    current_translation: str | None = None                          # set only for mode="shorten"
class TranslationRequest(DomainModel):
    provider_id: str; adapter: str; model: str | None; options: dict[str, str]
    prompt_revision: int; source_language: Literal["zh"] = "zh"; target_language: Literal["vi"] = "vi"
    mode: Literal["translate", "shorten"]; glossary: list[GlossaryEntry]   # sorted by source
    context_before: list[ContextLine]; items: list[TranslationItem]; context_after: list[ContextLine]
    def request_hash(self) -> str: ...                    # sha256_json(self.model_dump(mode="json"))
class TranslatedItem(DomainModel): segment_id: str; text: str
class TranslationResponse(DomainModel): items: list[TranslatedItem]; body_sha256: Sha256Hex; model_reported: str | None
class TTSRequest(DomainModel):
    provider_id: str; adapter: str; model: str | None; options: dict[str, str]
    voice_id: str; language: Literal["vi-VN"] = "vi-VN"; text: str
class TTSAudio(DomainModel): data: bytes; container: Literal["wav", "mp3", "ogg"]; body_sha256: Sha256Hex
class VoiceOption(DomainModel): voice_id: str; label: str; gender: str | None
class AdapterCapabilities(DomainModel):
    role: ProviderRoleField; billing_unit: str; supports_idempotency_key: bool
    option_keys: list[str]; default_model: str | None; voices: list[VoiceOption]; max_segments_per_request: int | None
class Translator(Protocol):
    capabilities: AdapterCapabilities
    def billing_units(self, request: TranslationRequest) -> float: ...   # conservative upper bound
    def translate(self, request: TranslationRequest, *, idempotency_key: str | None) -> TranslationResponse: ...
class TTSProvider(Protocol):
    capabilities: AdapterCapabilities
    def billing_units(self, request: TTSRequest) -> float: ...
    def synthesize(self, request: TTSRequest, *, idempotency_key: str | None) -> TTSAudio: ...
# providers/errors.py  (FrameFlowError subclasses; status_code 502 where surfaced)
class ProviderNotConfigured(FrameFlowError)       # PROVIDER_NOT_CONFIGURED, 409, details {"provider_id", "reason"}
class ProviderHttpError(FrameFlowError)           # raised by adapters for any provider error response;
    status: int; retry_after_s: float | None      #   code from map_http_status(status)
class ProviderResponseInvalid(FrameFlowError)     # TRANSLATION_RESPONSE_INVALID or TTS_AUDIO_INVALID; details {"reason"}
class ProviderUnreachable(FrameFlowError)         # PROVIDER_UNREACHABLE, retryable=True
class ProviderOutcomeUnknown(FrameFlowError)      # PROVIDER_OUTCOME_UNKNOWN
def map_http_status(status: int) -> ErrorCode     # 429 -> RATE_LIMITED; 401/403 -> AUTH_FAILED; else REQUEST_FAILED
# providers/http.py
class TransportPhase(StrEnum): before_first_byte = "before_first_byte"; after_first_byte = "after_first_byte"; unknown = "unknown"
class TransportFailure(Exception): phase: TransportPhase; cause_name: str
class PhaseRecordingTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport | None = None) -> None: ...   # default httpx.HTTPTransport(retries=0)
def classify_transport_exception(exc: BaseException) -> TransportPhase
def make_http_client(*, timeout: httpx.Timeout, transport: httpx.BaseTransport | None = None) -> httpx.Client
```

Classification rule (the only algorithm here): `PhaseRecordingTransport.handle_request` calls the inner transport; `httpx.ConnectError`, `httpx.ConnectTimeout`, `httpx.PoolTimeout` and `httpx.UnsupportedProtocol` are re-raised as `TransportFailure(before_first_byte)` chained from the original (DNS failure, refused connection and TLS handshake failure all surface as `ConnectError` from httpcore); every other exception becomes `TransportFailure(after_first_byte)`. `classify_transport_exception` walks `__cause__`/`__context__` (an SDK wraps transport errors) and returns the phase of the first `TransportFailure`; with none found it returns `unknown`. `make_http_client`: `follow_redirects=False`, `trust_env=True` (system proxies), wrapped transport; never logs bodies.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_provider_http.py
@pytest.mark.parametrize("exc,phase", [
    (httpx.ConnectError("[Errno 8] nodename nor servname provided"), "before_first_byte"),   # DNS
    (httpx.ConnectError("connection refused"), "before_first_byte"),
    (httpx.ConnectTimeout("connect timed out"), "before_first_byte"),
    (httpx.PoolTimeout("pool"), "before_first_byte"),
    (httpx.WriteError("broken pipe"), "after_first_byte"),
    (httpx.ReadTimeout("read timed out"), "after_first_byte"),
    (httpx.RemoteProtocolError("server disconnected"), "after_first_byte"),
    (RuntimeError("weird"), "after_first_byte"),
])
def test_transport_maps_httpx_errors_to_phase(exc, phase):
    client = make_http_client(timeout=httpx.Timeout(2.0), transport=PhaseRecordingTransport(httpx.MockTransport(raise_(exc))))
    with pytest.raises(TransportFailure) as e: client.post("https://provider.test/x", content=b"{}")
    assert e.value.phase == phase and classify_transport_exception(e.value) == phase

def test_classify_walks_wrapped_exception_chain():
    try:
        try: raise TransportFailure(TransportPhase.before_first_byte, "ConnectError")
        except TransportFailure as inner: raise RuntimeError("sdk wrapper") from inner
    except RuntimeError as outer:
        assert classify_transport_exception(outer) == "before_first_byte"

def test_unrelated_exception_classifies_unknown():
    assert classify_transport_exception(ValueError("x")) == "unknown"

def test_real_refused_loopback_port_is_before_first_byte(unused_tcp_port): ...   # http://127.0.0.1:<closed> -> before_first_byte
def test_real_tls_handshake_failure_is_before_first_byte(plaintext_loopback_server): ...  # https:// to a server answering "HTTP/1.1 400\r\n\r\n" -> before_first_byte
def test_real_server_closing_after_reading_request_is_after_first_byte(close_after_read_server): ...  # -> after_first_byte, server saw request bytes
def test_status_mapping():
    assert map_http_status(429) == "PROVIDER_RATE_LIMITED" and map_http_status(401) == "PROVIDER_AUTH_FAILED"
    assert map_http_status(500) == "PROVIDER_REQUEST_FAILED"
def test_translation_request_hash_changes_with_context_glossary_and_budget(): ...  # each field change -> different hash; same value -> same hash
```

Loopback helper fixtures (`unused_tcp_port`, `plaintext_loopback_server`, `close_after_read_server`) live in `tests/engine/localization/conftest.py`, use a `socket` bound to 127.0.0.1 in a daemon thread, and shut down at teardown.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_provider_http.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.providers`.

- [ ] **Step 3: Implement** `base.py`, `errors.py`, `http.py` with the signatures and rule above.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_provider_http.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/providers tests/engine/localization
git commit -m "feat(providers): add provider protocols, typed errors and phase-reporting HTTP transport"
```

---

## Task 3: ProviderRequest flow with spend reservation

**Files:**
- Create: `engine/frameflow/providers/ledger.py`
- Test: `tests/engine/localization/test_provider_ledger.py`

**Interfaces:**
- Consumes: `list_unresolved_provider_requests` (M1 provider/request_hash/job_id filters), `acknowledge_provider_requests`, `reserve_provider_request`, `mark_provider_request_sent`, `mark_provider_request_not_sent`, `resolve_provider_request`, `mark_provider_request_outcome_unknown`, `recover_provider_requests_on_startup`, `spend_usage`, `get_spend_limit`, `local_day_start_utc`, `SpendLimitUnset`, Task 2 errors and `classify_transport_exception`.
- Produces:

```python
@dataclass(frozen=True)
class ProviderCallSpec:
    provider_id: str; operation: Literal["translate", "translate_shorten", "tts"]
    segment_id: str | None; request_hash: str; billing_units: float; idempotency_key: str | None
@dataclass(frozen=True)
class SentCall(Generic[R]): request: ProviderRequest; value: R          # request.status == "sent"
def idempotency_key_for(job_id: str, request_hash: str) -> str           # sha256_bytes(f"{job_id}:{request_hash}".encode())[:40]
def run_provider_call(db: Database, *, attempt_id: str, spec: ProviderCallSpec, send: Callable[[], R],
                      pre_send_validate: Callable[[Transaction], None] | None = None) -> SentCall[R]
def record_provider_success(tx: Transaction, request_id: str, *, response_artifact_id: str | None,
                            response_hash: str | None) -> ProviderRequest
def record_provider_failure(db: Database, request_id: str) -> ProviderRequest       # sent -> failed, own transaction
@contextmanager
def provider_response_commit(db: Database, call: SentCall[R]) -> Iterator[SentCall[R]]
    # Caller wraps ALL response validation, file I/O, normalization and artifact/cache success commit.
    # On exit the request must be durably succeeded/failed, never sent. On any Exception or JobCancelled
    # (SystemExit/hard death bypasses cleanup for crash simulation)
    # while still sent: own tx mark outcome_unknown, retain reservation, raise ProviderOutcomeUnknown.
    # If DB remains unavailable, leave durable sent intact and raise ProviderOutcomeUnknown; M5 inspects
    # unresolved rows before any retry. A previously committed succeeded/failed row is not demoted.
```

`run_provider_call` algorithm (each numbered step is its own committed transaction except `send`):

```
1. limit = get_spend_limit(conn, spec.provider_id); limit is None -> raise SpendLimitUnset
   cost = None if limit.unit_price is None else spec.billing_units * limit.unit_price
   tx: row = reserve_provider_request(tx, job_attempt_id=attempt_id, segment_id=spec.segment_id,
            provider=spec.provider_id, operation=spec.operation, request_hash=spec.request_hash,
            idempotency_key=spec.idempotency_key, reserved_cost=cost)      # refusals propagate, no row
2. tx: check_attempt_fence for attempt's job; unresolved = list_unresolved_provider_requests(tx.conn,
       provider=spec.provider_id, request_hash=spec.request_hash), excluding row.id.
   If unresolved exists: mark this prepared row not_sent (release only its reservation), commit; raise ProviderOutcomeUnknown
   without calling send. An acknowledgement changes earlier rows' acknowledged_at, never their cost/status.
   Otherwise invoke pre_send_validate(tx), when supplied, in this SAME transaction before marking sent. If validation raises DependenciesStale, persist this prepared row as not_sent, commit and raise the validation error outside the transaction; no send and no cost reservation retained. Otherwise mark_provider_request_sent(tx, row.id). Commit immediately BEFORE send().
   This transmission-time gate applies to every job/attempt/operation, including already-queued identical jobs.
3. value = send()
   ProviderHttpError | ProviderResponseInvalid -> tx resolve_provider_request(status="failed"); re-raise
   other exception e: phase = classify_transport_exception(e)
       before_first_byte -> tx mark_provider_request_not_sent; raise ProviderUnreachable from e
       else              -> tx mark_provider_request_outcome_unknown; raise ProviderOutcomeUnknown from e
4. return SentCall(row_after_step_2, value)                                 # caller writes files, then record_provider_success
```

The caller uses `with provider_response_commit(db, call):` around the entire response-to-success-commit interval and persists artifact/cache plus `succeeded` atomically through `record_provider_success`. A hard process death leaves `sent` for startup recovery; disk errors, normalization failure, cancellation or DatabaseBusy are handled immediately by the wrapper. Known response validation failure may durably call `record_provider_failure` before raising; that billed failure retains its reservation and needs no uncertain-outcome consent. Worker cancellation may keep Job cancelled, but the ledger row remains unresolved and retry still requires acknowledgement across all attempts (R20).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_provider_ledger.py  (attempt fixture: running JobAttempt from make_job(state="running"))
def test_success_leaves_sent_until_recorded_then_succeeded(app_db, attempt, configured_providers):
    call = run_provider_call(app_db, attempt_id=attempt.id, spec=spec(units=2.0), send=lambda: "ok")
    assert call.request.status == "sent" and call.value == "ok"
    with app_db.transaction() as tx: r = record_provider_success(tx, call.request.id, response_artifact_id=None, response_hash="ab"*32)
    assert r.status == "succeeded" and spend_usage(app_db.connection(), "llm-test", DAY_START) == 2.0

def test_sent_is_committed_before_send_is_called(app_db, attempt, configured_providers):
    def send():
        with app_db.read() as conn:     # separate snapshot sees the committed row
            assert [r.status for r in list_unresolved_provider_requests(conn, job_attempt_id=attempt.id)] == ["sent"]
        return "ok"
    run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=send)

@pytest.mark.parametrize("exc", [httpx.ConnectError("dns"), httpx.ConnectTimeout("t"), ssl_handshake_connect_error()])
def test_dns_connect_or_tls_failure_is_not_sent_and_releases_reservation(app_db, attempt, configured_providers, exc):
    with pytest.raises(ProviderUnreachable):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(units=5.0), send=failing_through_transport(exc))
    assert only_row(app_db).status == "not_sent" and spend_usage(app_db.connection(), "llm-test", DAY_START) == 0.0

@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.WriteError("w"), httpx.RemoteProtocolError("closed")])
def test_failure_after_first_byte_is_outcome_unknown(app_db, attempt, configured_providers, exc):
    with pytest.raises(ProviderOutcomeUnknown):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(units=5.0), send=failing_through_transport(exc))
    assert only_row(app_db).status == "outcome_unknown" and spend_usage(app_db.connection(), "llm-test", DAY_START) == 5.0

def test_unclassifiable_exception_is_outcome_unknown(app_db, attempt, configured_providers): ...   # send raises ValueError
def test_prequeued_matching_unknown_request_blocks_before_send_across_jobs(...): ...
def test_response_commit_disk_error_or_cancel_persists_unknown_and_reservation(...): ...
def test_response_commit_known_semantic_failure_stays_failed_not_unknown(...): ...
def test_provider_error_response_is_failed_and_keeps_reservation(app_db, attempt, configured_providers):
    # send raises ProviderHttpError(status=500) -> re-raised; row failed; usage == units
def test_rate_limit_is_failed_with_rate_limited_code(app_db, attempt, configured_providers): ...   # 429 -> code PROVIDER_RATE_LIMITED
def test_spend_cap_reached_inserts_nothing_and_never_sends(app_db, attempt, configured_providers):
    # daily_cap=3.0, units=5.0 -> SpendCapReached; send never called; zero rows
def test_unknown_price_refused_without_row(app_db, attempt): ...       # SpendLimit(unit_price=None) -> SpendPriceUnknown, zero rows
def test_missing_spend_limit_refused_with_limit_unset(app_db, attempt): ...   # SpendLimitUnset, zero rows
def test_crash_between_reserve_and_sent_recovers_to_not_sent(app_db, attempt, configured_providers, monkeypatch):
    # monkeypatch mark_provider_request_sent to raise SystemExit; then recover_provider_requests_on_startup -> not_sent_ids == [row.id]
def test_idempotency_key_is_stable_per_job_and_request():
    assert idempotency_key_for("j", "h") == idempotency_key_for("j", "h") != idempotency_key_for("j2", "h")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_provider_ledger.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.providers.ledger`.

- [ ] **Step 3: Implement** `providers/ledger.py` per the algorithm block.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_provider_ledger.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/providers/ledger.py tests/engine/localization/test_provider_ledger.py
git commit -m "feat(providers): add provider call ledger with not_sent/outcome_unknown classification"
```

---

## Task 4: Provider settings, keychain credentials, registry, runtime and settings routes

**Files:**
- Create: `engine/frameflow/providers/registry.py`, `runtime.py`, `engine/frameflow/api/schemas/localization.py`
- Modify: `engine/frameflow/api/routes/settings.py`
- Create: `tests/engine/localization/fakes.py`; extend `conftest.py` (`fake_translator`, `fake_tts`, `fake_audio`, `localization_runtime`; keys use M2's `keystore` fixture)
- Test: `tests/engine/localization/test_provider_settings_api.py`

**Interfaces:**
- Consumes: Task 1 repository, `put_spend_limit`, `list_spend_limits`, `spend_usage`, `local_day_start_utc`, `register_secret`, `ProjectDep`/`DbDep`/`ClockDep`, `ERROR_RESPONSES`, `ApiModel`, `ValidationFailed`, `NotFound`; M2 `KeyStore` (`get/set/delete(name)`; `KeyringKeyStore` service `FrameFlow`) via `AppContext.keystore`.
- Produces:

```python
# providers/registry.py
@dataclass(frozen=True)
class AdapterSpec:
    adapter: str; capabilities: AdapterCapabilities
    build: Callable[[ProviderConfig, str, httpx.Timeout], Translator | TTSProvider]   # (config, secret, timeout)
class ProviderRegistry:
    def register(self, spec: AdapterSpec) -> None: ...
    def get(self, adapter: str) -> AdapterSpec: ...           # KeyError -> callers raise ProviderNotConfigured
    def adapters(self) -> list[AdapterSpec]: ...
def default_registry() -> ProviderRegistry                    # "anthropic_structured" (Task 6) + "azure_tts" (Task 9)
# providers/runtime.py
@dataclass
class LocalizationRuntime:
    registry: ProviderRegistry; keystore: KeyStore; audio: AudioOps     # keystore is AppContext.keystore (R10)
    http_timeout: httpx.Timeout = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)
def configure_localization_runtime(runtime: LocalizationRuntime | None) -> None
def current_localization_runtime() -> LocalizationRuntime     # RuntimeError("localization runtime not configured")
def provider_key_name(provider_id: str) -> str                 # f"provider:{provider_id}"
def build_translator_for_config(config: ProviderConfig) -> Translator
    # immutable nonsecret config; current credential from runtime KeyStore only; register_secret before use;
    # validate role/adapter/options, no current-settings lookup; build_translator delegates after DB config lookup
def build_translator(conn, provider_id: str) -> tuple[ProviderConfig, Translator]   # key read -> register_secret; ProviderNotConfigured(reason=
def build_tts(conn, provider_id: str) -> tuple[ProviderConfig, TTSProvider]         #   "unknown_provider"|"wrong_role"|"unknown_adapter"|"key_missing")
# api/schemas/localization.py
class ProviderSettingsItem(ApiModel):
    provider_id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]
    role: ProviderRoleField; adapter: str; model: str | None = None; options: dict[str, str] = {}
    unit_price: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None = None
    daily_cap: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None = None
class ProviderSettingsPut(ApiModel): providers: list[ProviderSettingsItem]          # full replacement
class ProviderSettingsView(ProviderSettingsItem):
    billing_unit: str; key_present: bool; capabilities: AdapterCapabilities; usage_today: float
class ProviderSettingsResponse(ApiModel): providers: list[ProviderSettingsView]
class ProviderCredentialPut(ApiModel): value: Annotated[SecretStr, Field(min_length=1, max_length=2048)]
class ProviderCredentialState(ApiModel): provider_id: str; key_present: bool
```

Routes (module `settings.py`, tag `settings`):
- `GET /settings/providers` → `ProviderSettingsResponse`, sorted by `provider_id`; `usage_today = spend_usage(conn, provider_id, local_day_start_utc(clock.now()))`.
- `PUT /settings/providers` → validates all items (unique `provider_id`; adapter registered; `role == capabilities.role`; `options` keys ⊆ `capabilities.option_keys`; Azure region value passes the Task 9 allowlist/URL validation before storage), then in one transaction `replace_provider_configs`, `put_spend_limit(SpendLimit(provider, billing_unit=capabilities.billing_unit, unit_price, daily_cap, updated_at))` when `daily_cap` is set, `delete_spend_limit` when it is `None` or the provider was removed; after commit calls `keystore.delete(provider_key_name(id))` for removed providers. Any invalid item → 422 `VALIDATION_FAILED` with `field_errors["providers.<i>.<field>"]`, nothing written. Returns the GET body.
- `PUT /settings/providers/{provider_id}/credential` → 404 unless the provider exists; `register_secret(value)` then `keystore.set(provider_key_name(provider_id), value)`; returns `ProviderCredentialState(key_present=True)`.
- `DELETE /settings/providers/{provider_id}/credential` → idempotent; 404 unless the provider exists; returns `key_present=False`.

Routes obtain the runtime with `current_localization_runtime()`; `fakes.py` provides `FakeTranslator`/`FakeTTS` adapters registered as `fake_llm` (billing_unit `"1k_tokens"`, `supports_idempotency_key=False`, `max_segments_per_request=30`) and `fake_tts` (billing_unit `"1k_chars"`, voices `[vi-test-1, vi-test-2]`); both accept a constructor flag `supports_idempotency_key`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_provider_settings_api.py
def test_put_then_get_providers_round_trip(api_client, project_headers):
    body = {"providers": [
        {"provider_id": "llm-test", "role": "translation", "adapter": "fake_llm", "model": "m1", "options": {}, "unit_price": 0.02, "daily_cap": 5.0},
        {"provider_id": "tts-test", "role": "tts", "adapter": "fake_tts", "model": None, "options": {}, "unit_price": None, "daily_cap": 2.0}]}
    r = api_client.put("/settings/providers", json=body, headers=project_headers)
    assert r.status_code == 200
    v = {p["provider_id"]: p for p in api_client.get("/settings/providers", headers=project_headers).json()["providers"]}
    assert v["llm-test"]["billing_unit"] == "1k_tokens" and v["llm-test"]["key_present"] is False
    assert v["tts-test"]["unit_price"] is None and v["tts-test"]["capabilities"]["voices"][0]["voice_id"] == "vi-test-1"

def test_put_rejects_unknown_adapter_wrong_role_unknown_option_and_duplicate_ids(api_client, project_headers): ...
    # each -> 422 VALIDATION_FAILED with the field path; GET afterwards unchanged
def test_null_daily_cap_removes_spend_limit(api_client, project_headers, app_db): ...   # get_spend_limit(...) is None
def test_removing_provider_deletes_its_key(api_client, project_headers, keystore): ...   # keystore.get("provider:tts-test") is None
def test_credential_put_and_delete_report_presence_only(api_client, project_headers, configured_providers):
    r = api_client.put("/settings/providers/llm-test/credential", json={"value": "sk-test-SECRET-123"}, headers=project_headers)
    assert r.json() == {"provider_id": "llm-test", "key_present": True}
    assert api_client.delete("/settings/providers/llm-test/credential", headers=project_headers).json()["key_present"] is False
def test_credential_for_unknown_provider_is_404(api_client, project_headers): ...
def test_provider_key_never_in_responses_or_logs(api_client, project_headers, configured_providers, app_data_dir, caplog):
    secret = "sk-test-NEVER-LEAK-7f3a"
    api_client.put("/settings/providers/llm-test/credential", json={"value": secret}, headers=project_headers)
    texts = [api_client.get("/settings/providers", headers=project_headers).text,
             api_client.put("/settings/providers/llm-test/credential", json={"value": ""}, headers=project_headers).text]  # 422 body
    logging.getLogger("frameflow.test").info("key=%s", secret)
    assert all(secret not in t for t in texts)
    assert secret not in caplog.text and secret not in (app_data_dir / "logs" / "sidecar.log").read_text()
def test_credential_stored_in_app_keystore_under_provider_name(api_client, project_headers, configured_providers, keystore):
    api_client.put("/settings/providers/llm-test/credential", json={"value": "sk-test-1"}, headers=project_headers)
    assert keystore.get("provider:llm-test") == "sk-test-1"
def test_build_translator_for_config_uses_frozen_adapter_not_current_settings(...): ...

def test_build_translator_reports_key_missing(app_db, configured_providers, keystore): ...  # keystore.delete("provider:llm-test") -> ProviderNotConfigured details reason "key_missing"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_provider_settings_api.py -v`
Expected: FAIL — 404/405 on `/settings/providers`, import errors.

- [ ] **Step 3: Implement** registry, runtime, schemas and the four routes as specified (no keychain wrapper of M4's own). `default_registry()` imports adapters lazily so Tasks 6 and 9 can register them; until then it returns an empty registry.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_provider_settings_api.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/providers engine/frameflow/api tests/engine/localization
git commit -m "feat(settings): add provider settings, spend limits and keychain credential routes"
```

---

## Task 5: Translation core — budget, chunks, cache keys, validation, context invalidation

**Files:**
- Create: `engine/frameflow/media/localization/__init__.py`, `budget.py`, `translation.py`, `context.py`
- Test: `tests/engine/localization/test_translation_core.py`

**Interfaces:**
- Consumes: `Segment`, `TranslationProfile`, `ProviderConfig`, Task 2 request models, `ProviderResponseInvalid`.
- Produces:

```python
# budget.py
DEFAULT_SPEAKING_RATE_SPS = 4.5
def count_syllables(text: str) -> int                         # whitespace-separated tokens containing a letter or digit
def target_syllables(duration_ms: int, speaking_rate_sps: float) -> int     # max(1, floor(duration_ms * rate / 1000))
def shortened_target_syllables(current_syllables: int, raw_ms: int, available_ms: int, max_speed: float) -> int
    # max(1, min(current_syllables - 1, floor(current_syllables * available_ms * max_speed / raw_ms)))
# translation.py
CONTEXT_WINDOW_N = 2
MAX_SEGMENTS_PER_REQUEST = 30
MAX_SOURCE_CHARS_PER_REQUEST = 4000
SUPPORTED_PROMPT_REVISIONS: Mapping[int, str]                 # {1: <system prompt text, revision 1>}
def relevant_glossary(glossary: Mapping[str, str], texts: Iterable[str]) -> list[GlossaryEntry]   # terms occurring in texts, sorted
def plan_translation_requests(active: Sequence[Segment], target_ids: Collection[str], *, config: ProviderConfig,
                              profile: TranslationProfile, max_segments: int) -> list[TranslationRequest]
def build_shorten_request(active: Sequence[Segment], segment: Segment, *, current_translation: str, target: int,
                          config: ProviderConfig, profile: TranslationProfile) -> TranslationRequest
def validate_translation_response(request: TranslationRequest, items: Sequence[TranslatedItem]) -> dict[str, str]
    # ProviderResponseInvalid(code=TRANSLATION_RESPONSE_INVALID, details={"reason": "missing"|"duplicate"|"unexpected"|"reordered"|"empty_text"|"count"})
# context.py
@dataclass(frozen=True)
class SegmentKey: id: str; source_text: str
def compute_context_stale_ids(before: Sequence[SegmentKey], after: Sequence[SegmentKey], *, n: int = CONTEXT_WINDOW_N) -> set[str]
```

`plan_translation_requests` (deterministic, so the same state always yields the same cache keys): walk `active` (ordinal order); group target segments into runs of consecutive positions; split each run into chunks of at most `min(max_segments, MAX_SEGMENTS_PER_REQUEST)` items and `MAX_SOURCE_CHARS_PER_REQUEST` source characters (a single longer segment is its own chunk); `context_before` = up to 2 active segments immediately before the chunk's first item, `context_after` = up to 2 immediately after its last item (source text only, in order); `target_syllables` per item from its duration and `profile.speaking_rate_sps`; `glossary = relevant_glossary(profile.glossary, items + context texts)`; `mode="translate"`; `prompt_revision = profile.prompt_revision` (not in `SUPPORTED_PROMPT_REVISIONS` → `ConfigInvalid`). `max_segments` is the adapter's `capabilities.max_segments_per_request`.

`compute_context_stale_ids`: changed-in-before = IDs absent from `after` or whose text differs; changed-in-after = IDs absent from `before` or whose text differs; collect IDs within `n` positions of every changed position in `before` and in `after`; return those present in `after` and not themselves changed. The editor milestone (M7) calls it inside the EditorDraft save and sets `translation_status="context_stale"` on returned segments whose status is `complete`; segments whose own source text changed get `stale` there.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_translation_core.py
def test_count_syllables_vietnamese():
    assert count_syllables("Xin chào các bạn, hôm nay 2 người!") == 8
def test_target_syllables_uses_rate_and_floor():
    assert target_syllables(2000, 4.5) == 9 and target_syllables(100, 4.5) == 1
def test_shortened_target_is_strictly_smaller():
    assert shortened_target_syllables(12, raw_ms=3500, available_ms=2850, max_speed=1.2) == 11
    assert shortened_target_syllables(12, raw_ms=9000, available_ms=2000, max_speed=1.2) == 3

def test_chunks_cover_runs_with_two_context_lines_each_side(segs10):   # 10 active segments s0..s9
    reqs = plan_translation_requests(segs10, {"s2", "s3", "s7"}, config=CFG, profile=PROFILE, max_segments=30)
    assert [[i.segment_id for i in r.items] for r in reqs] == [["s2", "s3"], ["s7"]]
    assert [c.source_text for c in reqs[0].context_before] == [segs10[0].source_text, segs10[1].source_text]
    assert [c.source_text for c in reqs[0].context_after] == [segs10[4].source_text, segs10[5].source_text]
    assert [c.source_text for c in reqs[1].context_after] == [segs10[8].source_text, segs10[9].source_text]
def test_chunking_respects_max_segments(): ...            # 65 consecutive targets, max 30 -> sizes [30, 30, 5]
def test_context_truncated_at_edges(): ...                 # target s0 -> context_before == []
def test_glossary_filtered_to_terms_present_and_sorted(): ... # {"王总": "Sếp Vương", "无关": "x"} -> only 王总 when present
def test_cache_key_changes_with_neighbor_text_glossary_budget_model_and_prompt_revision(segs10): ...
def test_cache_key_stable_for_identical_state(segs10): ...
def test_unsupported_prompt_revision_raises_config_invalid(segs10): ...

@pytest.mark.parametrize("ids,reason", [
    (["a", "b"], "missing"), (["a", "b", "c", "c"], "duplicate"), (["a", "b", "x"], "unexpected"),
    (["b", "a", "c"], "reordered")])
def test_validate_rejects_id_mismatch(ids, reason):
    req = request_with_items(["a", "b", "c"])
    with pytest.raises(ProviderResponseInvalid) as e:
        validate_translation_response(req, [TranslatedItem(segment_id=i, text="t") for i in ids])
    assert e.value.code == "TRANSLATION_RESPONSE_INVALID" and e.value.details["reason"] == reason
def test_validate_rejects_blank_text(): ...                # "  " -> empty_text
def test_validate_returns_stripped_mapping(): ...           # " Xin chào " -> "Xin chào"

KEYS = lambda s: [SegmentKey(c, c.upper()) for c in s]
def test_context_stale_after_text_edit():
    after = [SegmentKey(k.id, "EDITED" if k.id == "c" else k.source_text) for k in KEYS("abcdef")]
    assert compute_context_stale_ids(KEYS("abcdef"), after) == {"a", "b", "d", "e"}
def test_context_stale_after_delete():
    assert compute_context_stale_ids(KEYS("abcdef"), KEYS("abdef")) == {"a", "b", "d", "e"}
def test_context_stale_after_split():
    after = KEYS("ab") + [SegmentKey("c1", "C1"), SegmentKey("c2", "C2")] + KEYS("def")
    assert compute_context_stale_ids(KEYS("abcdef"), after) == {"a", "b", "d", "e"}
def test_context_stale_after_merge():
    after = KEYS("ab") + [SegmentKey("m", "CD")] + KEYS("ef")
    assert compute_context_stale_ids(KEYS("abcdef"), after) == {"a", "b", "e", "f"}
def test_context_stale_after_create_at_end():
    assert compute_context_stale_ids(KEYS("abc"), KEYS("abc") + [SegmentKey("z", "Z")]) == {"b", "c"}
def test_no_change_marks_nothing():
    assert compute_context_stale_ids(KEYS("abc"), KEYS("abc")) == set()
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_translation_core.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.localization`.

- [ ] **Step 3: Implement** `budget.py`, `translation.py`, `context.py`. Prompt revision 1 instructs: translate each item from Chinese to natural spoken Vietnamese; use context lines only for meaning; apply the glossary exactly; aim for `target_syllables` (for `mode="shorten"`, produce a shorter paraphrase of `current_translation` at or under the target while keeping meaning, names and numbers); return JSON `{"translations": [{"id", "text"}]}` with every item ID in input order and nothing else.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_translation_core.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/localization tests/engine/localization/test_translation_core.py
git commit -m "feat(localization): add translation chunk planning, validation and context invalidation"
```

---

## Task 6: Structured-output LLM translation adapter (default candidate)

Task 0 selects the LLM provider. Default candidate: Anthropic Messages API through the official Python SDK, model `claude-opus-5-5` (configurable per provider settings), structured output via `output_config.format = {"type": "json_schema", "schema": TRANSLATION_SCHEMA}`, `output_config.effort = "medium"`. If Task 0 selects another provider, replace only this file and its test with an adapter satisfying the same `Translator` protocol and tests.

**Files:**
- Create: `engine/frameflow/providers/translation_anthropic.py`
- Modify: `engine/frameflow/providers/registry.py` (register in `default_registry()`)
- Test: `tests/engine/localization/test_translation_adapter.py`

**Interfaces:**
- Consumes: `Translator`, `TranslationRequest/Response`, `SUPPORTED_PROMPT_REVISIONS`, `PhaseRecordingTransport`, `ProviderHttpError`, `ProviderResponseInvalid`.
- Produces: `AnthropicTranslator(config: ProviderConfig, api_key: str, timeout: httpx.Timeout, *, transport: httpx.BaseTransport | None = None)`; `ANTHROPIC_ADAPTER_SPEC: AdapterSpec` with `adapter="anthropic_structured"`, `billing_unit="1k_tokens"`, `supports_idempotency_key=False`, `option_keys=["effort"]`, `default_model="claude-opus-5-5"`, `max_segments_per_request=30`; `TRANSLATION_SCHEMA` (object with required array `translations` of `{id: string, text: string}`, `additionalProperties: false` at every level).

Decisions:
- Client: `anthropic.Anthropic(api_key=..., max_retries=0, timeout=timeout, http_client=anthropic.DefaultHttpxClient(transport=PhaseRecordingTransport(...)))`. `max_retries=0` is mandatory: SDK retries would resend a possibly billed request without a ledger row. The transport class must come from the same httpx distribution the installed SDK uses; verify with the SDK's `DefaultHttpxClient` at implementation.
- Request: `max_tokens=16000`, `system=SUPPORTED_PROMPT_REVISIONS[request.prompt_revision]`, one user message containing `canonical_json` of `{mode, source_language, target_language, glossary, context_before, items, context_after}`. Thinking is left at the model default (adaptive); `max_tokens` bounds thinking plus output.
- `billing_units(request) = (len(user_json_bytes) + len(system_prompt_bytes) + 16000) / 1000` — byte count is an upper bound on input tokens; set `unit_price` to the higher of the provider's input/output price per 1k tokens.
- Response: `anthropic.APIStatusError` → `ProviderHttpError(status, retry_after_s from retry-after header)`; other SDK exceptions propagate (the ledger classifies via the chain). `stop_reason != "end_turn"` (e.g. `refusal`, `max_tokens`) or non-JSON first text block → `ProviderResponseInvalid(reason="stop_reason"|"not_json")`. `body_sha256` = sha256 of the first text block bytes; `model_reported = response.model`. Never log or store the raw body outside the attempt work dir.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_translation_adapter.py   (httpx.MockTransport fakes the Messages endpoint)
def test_sends_structured_output_request_and_parses_items():
    seen = []
    t = AnthropicTranslator(CFG, "sk-test", TIMEOUT, transport=mock(seen, ok_body({"translations": [{"id": A, "text": "Xin chào"}]})))
    resp = t.translate(REQ_ONE_ITEM, idempotency_key=None)
    body = json.loads(seen[0].content)
    assert body["model"] == "claude-opus-5-5" and body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["effort"] == "medium" and "temperature" not in body
    assert resp.items == [TranslatedItem(segment_id=A, text="Xin chào")]
def test_status_500_raises_provider_http_error_and_is_not_retried():
    seen = []; t = AnthropicTranslator(CFG, "sk-test", TIMEOUT, transport=mock(seen, status=500))
    with pytest.raises(ProviderHttpError) as e: t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert e.value.status == 500 and len(seen) == 1
def test_429_carries_retry_after(): ...
def test_refusal_stop_reason_is_invalid_response(): ...      # stop_reason "refusal" -> ProviderResponseInvalid reason "stop_reason"
def test_read_timeout_classifies_after_first_byte():
    t = AnthropicTranslator(CFG, "sk-test", TIMEOUT, transport=mock_raise(httpx.ReadTimeout("t")))
    with pytest.raises(Exception) as e: t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert classify_transport_exception(e.value) == "after_first_byte"
def test_connect_error_classifies_before_first_byte(): ...
def test_billing_units_upper_bound_includes_max_tokens(): ...  # >= (bytes of body + 16000) / 1000
def test_api_key_not_in_exception_text(): ...                  # str(exc) and repr(exc) lack "sk-test"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_translation_adapter.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.providers.translation_anthropic`.

- [ ] **Step 3: Implement** the adapter and register it.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_translation_adapter.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/providers tests/engine/localization/test_translation_adapter.py
git commit -m "feat(providers): add structured-output LLM translation adapter"
```

---

## Task 7: Translate job handler and job creation

**Files:**
- Create: `engine/frameflow/media/localization/translate_handler.py`, `engine/frameflow/media/localization/jobs.py` (translate part)
- Extend: `tests/engine/localization/conftest.py` (`run_job`, `finish_like_worker`)
- Test: `tests/engine/localization/test_translate_handler.py`

**Interfaces:**
- Consumes: M1 `set_voice_artifact_status`; M2 `JobContext`, `HandlerOutcome`, `register_handler`; M3 `set_job_input`, `get_job_input`; M1 `create_job`, `check_attempt_fence`, `attach_segment_result`, `SegmentResultUpdate`, `insert_artifact`, `list_active_segments`, `get_source_video`; Tasks 1–5.
- Produces:

```python
# jobs.py
def create_translate_job(tx, *, source: SourceVideo, segment_refs: Sequence[SegmentRef] | None,
                         next_job_id: str | None = None) -> Job
    # kind translate, state created; refs None -> scope "auto" (first run resolves pending + stale, never context_stale;
    # localization_runs then freezes those targets/chunks across every retry, including failed chunks);
    # input_snapshot_hash = sha256_json(input); set_job_input(tx, job.id, input.model_dump(mode="json")) in the same tx.
    # Caller enqueues (API) or chains (M5).
# translate_handler.py
def handle_translate(ctx: JobContext) -> HandlerOutcome
```

Handler algorithm:

```
input = LocalizationJobInput.model_validate(get_job_input(conn, job.id)); source = get_source_video(...)
settings = source.localization_settings  (None -> ProviderNotConfigured(reason="no_settings"))
first attempt only: read current provider config for settings.translation_profile.provider;
    freeze its full nonsecret provider_id/adapter/model/options plus profile into localization_runs.
first attempt only: resolve explicit current refs, or auto pending/stale targets; plan full semantic requests
    (ordered targets + hashes, neighboring context, profile/glossary/budgets, provider/model/options).
    Persist immutable localization_runs in tx after attempt fence. Other attempts load it unchanged.
Load frozen provider_config/profile from localization_runs; compare current selected provider and full current
    config/profile to that snapshot before building an adapter. If changed -> waiting_review/DEPENDENCIES_STALE, no send.
translator = build_translator_for_config(frozen_provider_config)  # never select a current different provider
config = frozen_provider_config
for i, req in enumerate(frozen requests):
    ctx.cancel.raise_if_cancelled(); ctx.progress(i / len(requests), "translating")
    if get_localization_promotion(job.id, req.request_hash()) exists:
        verify its stored POST-attachment target hashes, active extraction and semantic context still match.
        If yes reuse outcome without attachment/revision bump; if changed return waiting_review/DEPENDENCIES_STALE.
        A skipped dependency outcome remains waiting_review until a NEW localization job is requested.
    cached = get_translation_cache(conn, req.request_hash())
    if cached covers every item: results = cached
    else:
        call = run_provider_call(db, attempt_id=attempt.id, spec=ProviderCallSpec(config.provider_id, "translate", None,
                 req.request_hash(), translator.billing_units(req), idempotency_key_for(job.id, hash) if supported else None),
                 send=lambda: translator.translate(req, idempotency_key=...),
                 pre_send_validate=lambda tx: validate_frozen_translation_send(tx, job, req, frozen_provider_config, frozen_profile))
        with provider_response_commit(db, call):
            try results = validate_translation_response(req, call.value.items)
            except ProviderResponseInvalid: record_provider_failure(db, call.request.id); raise
            write work_dir/translation/<request_id>.json ({request_hash, items, model_reported}; no raw body)
            tx: insert artifact with unique request-id-qualified path; record_provider_success; put_translation_cache
    tx: check_attempt_fence(job.id, attempt.id, job.input_snapshot_hash)
        Reconstruct this request's semantic dependencies from tx.conn using the SAME frozen target/chunk order.
        Compare full request_hash, target content hashes, active_extraction_id and provider config/voice profile
        revision/values, not only each target's content_hash. If any differ, do NOT attach: retain cache;
        record skipped/stale dependency outcome, return waiting_review/DEPENDENCIES_STALE (new job required).
        For each current target: attach_segment_result(translated_text=results[id], translation_status="complete");
            call set_voice_artifact_status(tx, existing_voice_ids, "stale") and mark_voice_track_stale(tx, source.id) in same tx.
        put_localization_promotion(job.id, request_hash, attached IDs, POST-attachment hashes/context and outcome) in the SAME transaction.
on known ProviderHttpError / ProviderUnreachable / durably recorded ProviderResponseInvalid for chunk k:
    tx: fence + full semantic revalidation; mark only still-current targets failed; re-raise (worker -> failed)
on ProviderOutcomeUnknown: return HandlerOutcome("waiting_review", PROVIDER_OUTCOME_UNKNOWN)
on SpendCapReached / SpendPriceUnknown / SpendLimitUnset: return HandlerOutcome("waiting_review", e.code)
return HandlerOutcome("completed") only when every frozen target/chunk is durably promoted or explicitly irrelevant;
    unresolved/skipped changed dependencies instead return waiting_review/DEPENDENCIES_STALE.

```

`validate_frozen_translation_send` reconstructs the request from the same frozen chunk target order against current DB state; it compares request_hash, active extraction, target/context hashes, selected provider, full config (adapter/model/options) and profile/glossary/budgets with the frozen snapshots. It runs immediately before sent publication in the ledger transaction. Changed inputs stop before any paid call; checks after response still protect edits made during the network call. Failed-chunk retry reuses these frozen snapshots, never a newly selected provider.

A fence rejection (`AttemptFenceRejected`) propagates; the provider row and cache entries committed before it remain, so a later job reuses the result without a paid call.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_translate_handler.py
def test_retry_provider_or_model_change_blocks_before_adapter_send(...): ...
    # First attempt freezes A/model1/options1 and fails a later chunk. Switch selected provider to B (or mutate A model/options).
    # Retry -> waiting_review DEPENDENCIES_STALE; no adapter-B call, no new sent row, no cache poisoning under A request_hash.
def test_profile_changes_after_adapter_build_before_sent_are_not_sent(...): ...
    # Interleave a glossary/provider-config edit before pre_send_validate; prepared -> not_sent, no network, reservation released.

def test_translates_and_attaches_all_pending(app_db, localized_source, configured_providers, fake_translator, run_job):
    src, segs = localized_source([(0, 2000, "你好"), (2500, 4000, "谢谢")])
    job = new_translate_job(app_db, src, refs=None)
    assert run_job(job.id) == HandlerOutcome("completed")
    assert [s.translated_text for s in active(app_db, src)] == ["VI:你好", "VI:谢谢"]
    assert {s.translation_status for s in active(app_db, src)} == {"complete"}
    assert [r.status for r in provider_rows(app_db)] == ["succeeded"]
    assert get_source_video(app_db.connection(), src.id).editor_revision == src.editor_revision + 2

def test_second_job_hits_cache_without_provider_call(...): ...      # fake_translator.calls == 1 after two jobs (explicit refs)
def test_neighbor_or_glossary_edit_during_request_keeps_result_cache_only(...): ... # no attach/status reset; track stays stale
def test_retry_auto_scope_retries_original_failed_chunk_not_empty_selection(...): ...
def test_crash_after_chunk_promotion_reuses_result_without_revision_bump_or_paid_call(...): ...
def test_two_identical_prequeued_jobs_second_blocked_after_first_unknown(...): ...
def test_post_response_disk_normalization_cancel_and_databasebusy_become_unknown(...): ...
def test_translation_attachment_stales_voice_and_track_atomically(...): ...
def test_context_change_misses_cache(...): ...                      # edit neighbor source text -> new call
def test_auto_scope_skips_context_stale_and_complete(...): ...      # statuses pending/stale translated; context_stale untouched

def test_reordered_response_rejects_chunk_and_attaches_nothing(app_db, localized_source, configured_providers, fake_translator, run_job):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二"), (3000, 4000, "三")])
    fake_translator.script(reorder=True)
    with pytest.raises(ProviderResponseInvalid): run_job(new_translate_job(app_db, src, refs=None).id)
    assert all(s.translated_text is None for s in active(app_db, src))
    assert {s.translation_status for s in active(app_db, src)} == {"failed"}
    assert provider_rows(app_db)[0].status == "failed" and spend_usage_today(app_db, "llm-test") > 0
    assert get_translation_cache(app_db.connection(), fake_translator.calls[0].request_hash()) == {}

def test_partial_success_keeps_first_chunk_and_fails_second(...):
    # 35 consecutive segments, max 30 -> chunk 1 ok, chunk 2 raises ProviderHttpError(500)
    # -> raises; first 30 complete, last 5 failed; rows [succeeded, failed]
def test_rate_limit_fails_job_with_rate_limited_and_keeps_reservation(...): ...  # 429 -> PROVIDER_RATE_LIMITED, row failed
def test_connect_failure_fails_job_unreachable_and_releases_reservation(...): ... # ProviderUnreachable; row not_sent; usage 0
def test_spend_cap_reached_returns_waiting_review_and_sends_nothing(...):
    # daily_cap tiny -> HandlerOutcome("waiting_review", "SPEND_CAP_REACHED"); fake_translator.calls == []; zero rows

def test_translation_for_segment_edited_mid_flight_is_cache_only(app_db, localized_source, configured_providers, fake_translator, run_job):
    src, segs = localized_source([(0, 2000, "你好")])
    fake_translator.script(side_effect=lambda: patch_source_text(app_db, segs[0].id, "您好"))   # editor save during the call
    assert run_job(new_translate_job(app_db, src, refs=None).id).state == "waiting_review"
    seg = get_segment(app_db.connection(), segs[0].id)
    assert seg.translated_text is None and seg.source_text == "您好"
    assert get_translation_cache(app_db.connection(), fake_translator.calls[0].request_hash()) == {segs[0].id: "VI:你好"}

def test_late_result_from_cancelled_attempt_kept_only_in_cache(app_db, localized_source, configured_providers, fake_translator, run_job):
    src, segs = localized_source([(0, 2000, "你好")]); job = new_translate_job(app_db, src, refs=None)
    fake_translator.script(side_effect=lambda: cancel(app_db, job.id))
    with pytest.raises(AttemptFenceRejected): run_job(job.id)
    assert get_segment(app_db.connection(), segs[0].id).translated_text is None
    assert provider_rows(app_db)[0].status == "succeeded"
    job2 = new_translate_job(app_db, src, refs=None); run_job(job2.id)
    assert len(fake_translator.calls) == 1 and get_segment(app_db.connection(), segs[0].id).translated_text == "VI:你好"

def test_response_received_then_crash_before_commit_is_outcome_unknown_and_not_resent(
        app_db, localized_source, configured_providers, fake_translator, run_job, monkeypatch, finish_like_worker):
    src, _ = localized_source([(0, 2000, "你好")]); job = new_translate_job(app_db, src, refs=None)
    monkeypatch.setattr(translate_handler, "record_provider_success", raise_(SystemExit("killed")))
    with pytest.raises(SystemExit): run_job(job.id)
    with app_db.transaction() as tx: rec = recover_provider_requests_on_startup(tx)
    assert len(rec.outcome_unknown_ids) == 1 and len(fake_translator.calls) == 1
    # M5 recovery puts the job in waiting_review/PROVIDER_OUTCOME_UNKNOWN; a plain retry is refused:
    force_waiting_review(app_db, job.id, "PROVIDER_OUTCOME_UNKNOWN")
    with pytest.raises(AcknowledgementRequired), app_db.transaction() as tx: retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert len(fake_translator.calls) == 1

def test_outcome_unknown_returns_waiting_review(...): ...    # fake raises through transport ReadTimeout -> ("waiting_review", PROVIDER_OUTCOME_UNKNOWN)
def test_acknowledged_retry_sends_again_reusing_idempotency_key(app_db, localized_source, configured_providers, fake_translator, run_job, finish_like_worker):
    fake_translator.supports_idempotency_key = True
    fake_translator.script(raise_once=httpx.ReadTimeout("t"))
    job = new_translate_job(...); finish_like_worker(job.id, run_job(job.id))
    with app_db.transaction() as tx: retry_job(tx, job.id, acknowledge_possible_charge=True)
    assert run_job(job.id).state == "completed"
    keys = [c.idempotency_key for c in fake_translator.calls]
    assert len(keys) == 2 and keys[0] == keys[1] is not None
    assert [r.status for r in provider_rows(app_db)] == ["outcome_unknown", "succeeded"]
def test_create_translate_job_hash_covers_refs(...): ...     # different refs -> different input_snapshot_hash
def test_cancel_token_checked_between_chunks(...): ...        # cancel flag set after chunk 1 -> JobCancelled; one call made
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_translate_handler.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.localization.translate_handler`.

- [ ] **Step 3: Implement** `create_translate_job` and `handle_translate` per the algorithm; register `JobKind.translate` in `register_localization_handlers()` (called by the `localization_runtime` fixture now and by `install_localization` in Task 11).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_translate_handler.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/localization tests/engine/localization
git commit -m "feat(localization): add translate job handler with cache, ledger and attempt-fenced attach"
```

---

## Task 8: TTS fitting planner, WAV utilities, audio ops and voice-track assembly

**Files:**
- Create: `engine/frameflow/media/localization/fitting.py`, `wav.py`, `audio.py`
- Test: `tests/engine/localization/test_tts_fitting.py`

**Interfaces:**
- Consumes: `FittingOptions`, `sha256_json`, `JobContext.run_subprocess` (as `SubprocessRunner`), M2 `FfmpegTools`.
- Produces:

```python
# fitting.py
GAP_GUARD_MS = 150
FIT_VERSION = 1
RAW_AUDIO_FORMAT = "wav_s16le_48000_mono_v1"
@dataclass(frozen=True)
class FitPlan:
    kind: Literal["pad", "speed", "borrow", "overflow"]; speed: float
    voice_start_ms: int; voice_end_ms: int; borrow_limit_ms: int | None; overflow_ms: int
def borrow_limit_for(seg_end_ms: int, next_start_ms: int | None, duration_ms: int) -> int
    # max(seg_end_ms, min(next_start_ms - GAP_GUARD_MS, duration_ms)) ; no next -> max(seg_end_ms, duration_ms)
def plan_fit(*, raw_ms: int, start_ms: int, end_ms: int, borrow_limit_ms: int, options: FittingOptions) -> FitPlan
def raw_tts_key(*, text: str, config: ProviderConfig, voice: VoiceSettings) -> str
    # sha256_json({text, provider_id, adapter, model, options, voice_id, format: RAW_AUDIO_FORMAT})
def fit_key(*, raw_sha256: str, start_ms: int, end_ms: int, borrow_limit_ms: int | None, options: FittingOptions) -> str
    # sha256_json({raw_sha256, start_ms, end_ms, borrow_limit_ms (None if not allow_gap_borrow), max_speed, allow_gap_borrow, FIT_VERSION})
# voice-track identity: voice_track_config_hash (domain/voice_track.py, Task 1)
# wav.py   (canonical format: PCM s16le, 48000 Hz, mono -> 48 frames per ms)
@dataclass(frozen=True)
class WavInfo: sample_rate: int; channels: int; sample_width: int; frames: int
def read_wav_info(path: Path) -> WavInfo
def is_canonical(info: WavInfo) -> bool
def wav_duration_ms(info: WavInfo) -> int                     # ceil(frames / 48)
def write_fitted(src: Path, dst: Path, *, target_ms: int, max_trim_ms: int = 20) -> None
    # pad trailing silence to exactly target_ms*48 frames; trim only if excess <= max_trim_ms else ValueError
@dataclass(frozen=True)
class TrackEntry: start_ms: int; path: Path
def assemble_voice_track(entries: Sequence[TrackEntry], *, duration_ms: int, dst: Path) -> None
    # silence-filled source-length WAV; each entry written at start_ms*48; ValueError on overlap or out-of-bounds
# audio.py
SubprocessRunner = Callable[[list[str]], subprocess.CompletedProcess[bytes]]
class AudioOps(Protocol):
    def normalize(self, src: Path, dst: Path, *, run: SubprocessRunner) -> None: ...          # any provider container -> canonical WAV
    def time_stretch(self, src: Path, dst: Path, speed: float, *, run: SubprocessRunner) -> None: ...  # pitch-preserving
class FfmpegAudioOps:
    def __init__(self, tools: FfmpegTools) -> None: ...       # M2's FfmpegTools (R1); tools.ffmpeg None -> each call raises
                                                               #   FrameFlowError(FFMPEG_UNAVAILABLE, status 503) (M3's code, R12)
```

`plan_fit` algorithm (source time, before global speed; `slot = end − start`, `s = options.max_speed`):

```
raw <= slot                                   -> pad:    speed 1.0, voice_end = end
raw <= slot * s (+1e-9)                       -> speed:  speed = raw / slot, voice_end = end
need = ceil(raw / s)
allow_gap_borrow and start + need <= limit    -> borrow: speed = s, voice_end = start + need   (minimal borrow at max speed)
else                                          -> overflow: speed = s, voice_end = start + need,
                                                 overflow_ms = need - ((limit if allow_gap_borrow else end) - start)
```

FFmpeg argv (list, `shell=False`, via `run`): normalize `[ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-map_metadata", "-1", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", "-fflags", "+bitexact", dst]`; time-stretch the same with `"-filter:a", f"atempo={speed:.6f}"` before the codec arguments.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_tts_fitting.py
OPT = FittingOptions(max_speed=1.2, allow_gap_borrow=True, auto_shorten=True)
@pytest.mark.parametrize("raw,next_start,dur,opt,kind,speed,end,overflow", [
    (1500, 4000, 60000, OPT, "pad", 1.0, 3000, 0),
    (2400, 4000, 60000, OPT, "speed", 1.2, 3000, 0),
    (2401, 4000, 60000, OPT, "borrow", 1.2, 3001, 0),
    (3500, 4000, 60000, OPT, "overflow", 1.2, 3917, 67),
    (2401, 4000, 60000, OPT.model_copy(update={"allow_gap_borrow": False}), "overflow", 1.2, 3001, 1),
    (2401, 3100, 60000, OPT, "overflow", 1.2, 3001, 1),          # next too close: limit clamps to segment end
    (2401, None, 3500, OPT, "borrow", 1.2, 3001, 0),              # last segment borrows up to source end
])
def test_plan_fit_order(raw, next_start, dur, opt, kind, speed, end, overflow):
    p = plan_fit(raw_ms=raw, start_ms=1000, end_ms=3000, borrow_limit_ms=borrow_limit_for(3000, next_start, dur), options=opt)
    assert (p.kind, round(p.speed, 6), p.voice_end_ms, p.overflow_ms) == (kind, speed, end, overflow)

def test_gap_borrow_never_reaches_next_voice():
    for raw in range(100, 6000, 37):
        for next_start in range(3000, 5000, 53):
            p = plan_fit(raw_ms=raw, start_ms=1000, end_ms=3000,
                         borrow_limit_ms=borrow_limit_for(3000, next_start, 60000), options=OPT)
            if p.kind != "overflow":
                assert p.voice_end_ms <= max(3000, next_start - GAP_GUARD_MS) and p.voice_end_ms < next_start + (0 if next_start > 3000 else 1)
                assert ceil(raw / p.speed) <= p.voice_end_ms - 1000 + 1     # whole audio fits: nothing truncated

def test_fit_key_changes_with_timing_borrow_limit_and_options_but_not_text(): ...
def test_raw_key_ignores_timing_and_changes_with_voice_text_model(): ...
def test_write_fitted_pads_to_exact_length(tmp_path): ...       # 1000 ms source, target 1500 -> 72000 frames, tail zeros
def test_write_fitted_refuses_to_trim_more_than_20ms(tmp_path): ...
def test_assembled_track_places_each_voice_at_its_start_without_overlap(tmp_path):
    a = tone_wav(tmp_path / "a.wav", ms=1200, value=1000); b = tone_wav(tmp_path / "b.wav", ms=500, value=2000)
    assemble_voice_track([TrackEntry(1000, a), TrackEntry(4000, b)], duration_ms=6000, dst=tmp_path / "t.wav")
    frames = read_samples(tmp_path / "t.wav")
    assert len(frames) == 6000 * 48
    assert set(frames[:48000]) == {0} and set(frames[48000:48000 + 1200 * 48]) == {1000}
    assert set(frames[(2200) * 48:4000 * 48]) == {0} and set(frames[4000 * 48:4500 * 48]) == {2000}
def test_assembly_rejects_overlap_and_out_of_bounds(tmp_path): ...
def test_non_canonical_wav_detected(tmp_path): ...               # 44100 Hz stereo -> is_canonical False
@pytest.mark.requires_ffmpeg                                     # M2's marker: skipped when resolve_ffmpeg_tools finds no binary
def test_ffmpeg_time_stretch_hits_expected_length(tmp_path, ffmpeg_tools):   # 2400 ms tone at 1.2 -> within 20 ms of 2000 ms, canonical
    ...
def test_missing_ffmpeg_raises_ffmpeg_unavailable(tmp_path):
    with pytest.raises(FrameFlowError) as e:
        FfmpegAudioOps(FfmpegTools(ffmpeg=None, ffprobe=None)).time_stretch(tmp_path / "a.wav", tmp_path / "b.wav", 1.1, run=fail_if_called)
    assert e.value.code == "FFMPEG_UNAVAILABLE"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_tts_fitting.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.localization.fitting`.

- [ ] **Step 3: Implement** `fitting.py`, `wav.py`, `audio.py` per the signatures and algorithm; `FakeAudioOps` in `tests/engine/localization/fakes.py` implements `time_stretch` by index mapping to `round(frames / speed)` frames.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_tts_fitting.py -v`
Expected: all passed (the FFmpeg test passes or is reported skipped when FFmpeg is absent).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/localization tests/engine/localization
git commit -m "feat(localization): add TTS fitting planner, cache keys and voice-track assembly"
```

---

## Task 9: Vietnamese TTS adapter (default candidate)

Task 0 selects the TTS provider among Azure, Google Cloud, FPT.AI, Viettel AI and ElevenLabs. Default candidate: Azure AI Speech REST (`POST https://{region}.tts.speech.microsoft.com/cognitiveservices/v1`, headers `Ocp-Apim-Subscription-Key`, `Content-Type: application/ssml+xml`, `X-Microsoft-OutputFormat: riff-48khz-16bit-mono-pcm`, `User-Agent: FrameFlow`). If Task 0 selects another provider, replace only this file and its test.

**Files:**
- Create: `engine/frameflow/providers/tts_azure.py`
- Modify: `engine/frameflow/providers/registry.py`
- Test: `tests/engine/localization/test_tts_adapter.py`

**Interfaces:**
- Consumes: `TTSProvider`, `make_http_client`, `PhaseRecordingTransport`, `ProviderHttpError`, `ProviderResponseInvalid`.
- Produces: `AzureTTS(config: ProviderConfig, api_key: str, timeout: httpx.Timeout, *, transport: httpx.BaseTransport | None = None)`; `AZURE_ADAPTER_SPEC` with `adapter="azure_tts"`, `billing_unit="1k_chars"`, `supports_idempotency_key=False`, `option_keys=["region"]`, `default_model=None`, voices `[VoiceOption("vi-VN-HoaiMyNeural", "Hoài My", "female"), VoiceOption("vi-VN-NamMinhNeural", "Nam Minh", "male")]`.

Decisions: SSML `<speak version="1.0" xml:lang="vi-VN"><voice name="{voice_id}">{xml-escaped text}</voice></speak>`; `billing_units = len(ssml) / 1000` (whole SSML characters bound billed characters); missing `region` option → `ProviderNotConfigured(reason="option_missing")` at build; region must be an exact member of a committed `AZURE_PUBLIC_REGIONS` allowlist of Speech-supported public-cloud identifiers (initial set includes `southeastasia`, `eastasia`, `eastus`, `eastus2`, `westus`, `westus2`, `westus3`, `westeurope`, `northeurope`, `uksouth`, `australiaeast`, `japaneast`, `koreacentral`, `centralindia`, `canadacentral`, `brazilsouth`, `francecentral`, `germanywestcentral`, `swedencentral`, `switzerlandnorth`, `southafricanorth`, `uaenorth`; update this explicit set after provider verification, no arbitrary URL). Validate both settings PUT and adapter build. Construct URL only from the validated identifier; independently assert scheme `https`, hostname exactly `{region}.tts.speech.microsoft.com`, port absent/443, no userinfo/query/fragment before attaching the key. Disable redirects (`follow_redirects=False`); a 3xx is ProviderHttpError, never forward credentials; non-2xx → `ProviderHttpError`; 2xx body that is not a RIFF/WAVE header or is shorter than 44 bytes → `ProviderResponseInvalid(code=TTS_AUDIO_INVALID)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_posts_escaped_ssml_to_region_endpoint():
    seen = []; t = AzureTTS(cfg(region="southeastasia"), "k", TIMEOUT, transport=mock(seen, wav_bytes(500)))
    audio = t.synthesize(TTSRequest(..., voice_id="vi-VN-HoaiMyNeural", text="A & B <ok>"), idempotency_key=None)
    assert seen[0].url == "https://southeastasia.tts.speech.microsoft.com/cognitiveservices/v1"
    assert b"A &amp; B &lt;ok&gt;" in seen[0].content and seen[0].headers["X-Microsoft-OutputFormat"] == "riff-48khz-16bit-mono-pcm"
    assert audio.container == "wav"
def test_non_wav_body_is_tts_audio_invalid(): ...
def test_401_maps_to_auth_failed(): ...
def test_read_timeout_classifies_after_first_byte(): ...
def test_missing_region_is_not_configured(): ...
def test_malicious_region_rejected_before_transport(): ...  # attacker.example/collect?, @, slash, colon, whitespace, unknown id
def test_azure_redirect_never_forwards_provider_key(): ...  # 302 to external URL; one request only
def test_billing_units_counts_ssml_chars(): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_tts_adapter.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.providers.tts_azure`.

- [ ] **Step 3: Implement** the adapter and register it in `default_registry()`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_tts_adapter.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/providers tests/engine/localization/test_tts_adapter.py
git commit -m "feat(providers): add Vietnamese TTS adapter"
```

---

## Task 10: TTS job handler, shortened re-translation and voice dependencies

**Files:**
- Create: `engine/frameflow/media/localization/tts_handler.py`, `voice_deps.py`
- Modify: `engine/frameflow/media/localization/jobs.py` (`create_tts_job`, handler registration)
- Test: `tests/engine/localization/test_tts_handler.py`

**Interfaces:**
- Consumes: Tasks 1–9 (including `voice_track_config_hash`, `record_voice_track`, `get_voice_track`); M3 `set_job_input`/`get_job_input`; M1 `insert_voice_artifact`, `mark_artifacts_stale`, `attach_segment_result`, `check_attempt_fence`, `get_artifact`.
- Produces:

```python
# jobs.py
def create_tts_job(tx, *, source: SourceVideo, segment_refs: Sequence[SegmentRef] | None,
                   next_job_id: str | None = None) -> Job
    # refs None -> scope "auto": synthesize every voice-enabled active segment with translated text and no cached raw audio;
    # refs [] (explicit, empty) -> no provider calls: refit and reassemble from cached raw audio only
    # stores LocalizationJobInput(kind="tts") with set_job_input in the same tx (R3)
# voice_deps.py
@dataclass(frozen=True)
class VoiceDependencyReport:
    source_video_id: str
    voice_artifacts: dict[str, VoiceArtifact]   # segment_id -> ready, current fitted voice
    missing_segment_ids: list[str]              # voice-enabled, no current ready voice (incl. no translation)
    overflow_segment_ids: list[str]             # current voice exists only as failed overflow
    voice_track: Artifact | None                # current assembled track; None unless missing and overflow are empty
    @property
    def ready(self) -> bool: ...                # not missing and not overflow and voice_track is not None
def check_voice_dependencies(conn, source_video_id: str) -> VoiceDependencyReport   # DB only, no file I/O
def handle_tts(ctx: JobContext) -> HandlerOutcome
```

`check_voice_dependencies` recomputes, for each active voice-enabled segment (ordinal order): `raw_key` from current translated text, voice settings and provider config; the newest ready `tts_raw` artifact for it; `fit_key` from that artifact's sha256, the segment's start/end, `borrow_limit_for(end, next active start, source.duration_ms)` and fitting options; then `find_voice_artifact(segment_id, raw_key, fit_key)`. The track comes from `get_voice_track(conn, source_video_id)`: it is reported only when the ref exists, `stale` is false, its Artifact is `ready`, and that Artifact's `producer_config_hash == voice_track_config_hash(active segments, current ready voice artifacts)`; otherwise `voice_track` is `None` (the M7 editor save marks the ref stale on timing/text/voice changes, and the hash check catches anything it missed). Voice-disabled segments contribute silence and are not listed. M5 render enqueue rejects `not report.ready` with `DEPENDENCIES_STALE(affected_ids=missing + overflow)`; M7 PreviewManifest uses `report.voice_track`.

Handler first loads a durable completed TTS promotion for this job, if present: compare its stored POST-promotion active extraction, ordered segment hashes, provider/voice/fitting settings and current dependency report. If unchanged, return the same outcome/track with no writes; if changed return waiting_review/DEPENDENCIES_STALE rather than replaying stale work. On first run freeze the selected synthesis segment IDs/semantic source dependencies in `localization_runs` (auto scope is resolved once); partial attempts resume those IDs. Resolved request/caches use current validated content only and may not overwrite a changed segment.

Then process each active voice-enabled segment in ordinal order and assemble:

```
cancel check; progress
text missing                    -> record missing (all missing dependencies lead to waiting_review/DEPENDENCIES_STALE)
raw = cached tts_raw artifact (file present and size matches; else mark_artifacts_stale and treat as miss)
raw missing and segment in synth scope:
    call = run_provider_call(spec(provider, "tts", segment_id, raw_key, tts.billing_units(req), key)) ; send = tts.synthesize
    with provider_response_commit(db, call):
        write provider bytes to voice/<sid>/<raw_key>/<request_id>.provider.<ext>;
        normalize -> voice/<sid>/<raw_key>/<request_id>.raw.wav (unique within and across attempts);
        not canonical/empty -> record_provider_failure, TTS_AUDIO_INVALID
        tx: insert raw artifact (producer_step tts_raw, producer_config_hash raw_key); record_provider_success
raw missing and not in scope    -> missing
plan = plan_fit(raw_ms, start, end, borrow_limit, options)
plan.kind == "overflow" and options.auto_shorten and segment in synth scope and not yet shortened in this job:
    req = build_shorten_request(..., current_translation=text, target=shortened_target_syllables(...))
    shortened text via run_provider_call(operation "translate_shorten") + validate_translation_response (cache as Task 7)
    synthesize + normalize shortened text (as above, raw_key of the shortened text); replan
    fits     -> fitted audio from the shortened raw; tx: fence; if segment_is_current(original hash):
                  revalidate full shortening request dependencies in tx, not merely target hash;
                  attach_segment_result(translated_text=short, translation_status="complete", review_status="needs_review");
                  set_voice_artifact_status(tx, prior_voice_ids, "stale") and mark_voice_track_stale atomically before installing the new VoiceArtifact; keep underlying immutable Artifact files ready for pinned snapshots;
                  preserve Segment.user_edited_at (review status does not erase edit provenance);
                  insert VoiceArtifact for the new content (raw_key(short), fit_key)
    overflow -> keep original text; continue with the original raw's overflow plan
fitted = cached tts_fit artifact for fit_key, else time_stretch (speed != 1.0) + write_fitted(target = voice_end - start) -> voice/<sid>/<fit_key>/<attempt_id>.wav; tx insert artifact
tx: check_attempt_fence; if segment_is_current(hash used):
        insert VoiceArtifact(status ready, or failed with overflow_ms and fit=plan as dict) unless an identical one exists
        overflow -> attach_segment_result(review_status="needs_review") preserving user_edited_at
    else: skip (edited mid-flight; artifacts stay as cache)
after all segments: if none missing and none overflow:
    h = voice_track_config_hash(active segments, recorded ready voice artifacts)
    track = find_ready_artifact(producer_step="voice_track", producer_config_hash=h) with file present,
            else assemble_voice_track -> voice-track.wav and insert artifact (kind voice_track, producer_config_hash=h)
    tx: check_attempt_fence; re-read active extraction/segments/localization settings and check_voice_dependencies;
        recompute raw/fit keys and voice_track_config_hash from current state, not collected old rows.
        Require same active extraction and exact hash h, provider/voice/fitting settings and all ready dependencies.
        If changed: artifact remains cache-only, do not record_voice_track or clear stale; return waiting_review/DEPENDENCIES_STALE.
        Otherwise (insert artifact if new); record_voice_track(tx, source.id, track.id);
        persist put_localization_promotion(job.id, frozen TTS dependency hash, HandlerOutcome(completed, track.id), POST-promotion dependency signature)
        in this SAME transaction. At handler entry reuse a recorded outcome only if those dependencies still match.
outcome: any overflow -> ("waiting_review", TTS_OVERFLOW); ANY missing (in or outside synthesis scope, including refs=[]) -> ("waiting_review", DEPENDENCIES_STALE, affected_ids);
         spend refusals / outcome unknown / provider errors as in Task 7; else completed with track.id ONLY if assembly/promotion produced a defined current track
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_tts_handler.py  (fake_tts: 200 ms per syllable; FakeAudioOps)
def test_generates_fitted_voices_and_track(app_db, localized_source, configured_providers, fake_tts, run_job, project_root):
    src, segs = localized_source([(1000, 3000, "一"), (5000, 7000, "二")], duration_ms=8000)
    set_translations(app_db, segs, ["một hai ba", "bốn năm"])          # 600 ms and 400 ms raw
    out = run_job(new_tts_job(app_db, src, refs=None).id)
    rep = check_voice_dependencies(app_db.connection(), src.id)
    assert out.state == "completed" and out.output_artifact_id == rep.voice_track.id and rep.ready
    assert {v.status for v in rep.voice_artifacts.values()} == {"ready"}
    assert read_wav_info(project_root / rep.voice_track.path).frames == 8000 * 48
    assert [r.operation for r in provider_rows(app_db)] == ["tts", "tts"]
    ref = get_voice_track(app_db.connection(), src.id)
    assert ref.artifact_id == rep.voice_track.id and ref.stale is False
    assert rep.voice_track.producer_config_hash == voice_track_config_hash(active(app_db, src), list(rep.voice_artifacts.values()))

def test_timing_edit_reuses_raw_tts_and_refits_only(...):
    # run; change segs[0].end_ms 3000->2500 via update_segment + mark_voice_track_stale (as M7's save does);
    # check_voice_dependencies(...).voice_track is None; run create_tts_job(refs=[]) -> fake_tts.calls unchanged,
    # new tts_fit artifact for segs[0], new voice_track recorded (get_voice_track: new artifact_id, stale False), report ready
def test_shortening_paths_differ_from_original_and_keep_original_raw_bytes(...): ...
def test_editor_change_during_assembly_cannot_refresh_track_pointer(...): ...
def test_partial_or_empty_scope_with_missing_outside_audio_waits_without_undefined_track(...): ...
def test_retry_after_track_promotion_reuses_completed_outcome(...): ...
def test_stale_voice_track_ref_is_not_reported(...): ...     # record track, mark_voice_track_stale -> report.voice_track None, not ready
def test_track_hash_mismatch_is_not_reported_even_if_ref_fresh(...): ...  # change a segment's timing without marking stale -> voice_track None
def test_reassembly_with_unchanged_inputs_reuses_track_and_rerecords_it(...): ...  # second refit-only job: same artifact id, ref stale False
def test_text_change_requires_new_synthesis(...): ...       # refs=[] after translated_text change -> missing [segs[0].id], DependenciesStale
def test_voice_disabled_segment_is_silence_and_not_required(...): ...
def test_overflow_after_shortening_blocks_render(app_db, localized_source, configured_providers, fake_tts, fake_translator, run_job):
    src, segs = localized_source([(1000, 2000, "一"), (2300, 4000, "二")], fitting=FittingOptions(auto_shorten=True))
    set_translations(app_db, segs, ["a b c d e f g h i j", "k"])       # 2000 ms raw into 1000 ms slot
    fake_translator.script(shorten_text="a b c d e f g h")             # still 1600 ms > 1000*1.2, borrow limit 2150
    out = run_job(new_tts_job(app_db, src, refs=None).id)
    seg = get_segment(app_db.connection(), segs[0].id); rep = check_voice_dependencies(app_db.connection(), src.id)
    assert out == HandlerOutcome("waiting_review", "TTS_OVERFLOW")
    assert seg.review_status == "needs_review" and seg.translated_text == "a b c d e f g h i j"   # original kept
    assert rep.overflow_segment_ids == [segs[0].id] and rep.voice_track is None and not rep.ready
    assert [r.operation for r in provider_rows(app_db)].count("translate_shorten") == 1

def test_shortened_text_that_fits_is_attached_as_needs_review(...):
    # shorten_text "a b c d e" (1000 ms) -> fits; seg.translated_text == "a b c d e", review_status needs_review,
    # translation_status complete; rep.ready; outcome completed
def test_auto_shorten_disabled_reports_overflow_without_translation_call(...): ...
def test_gap_borrow_used_when_next_cue_is_far(...): ...     # VoiceArtifact.fit["kind"] == "borrow"; duration_ms == voice_end - start
def test_voice_for_segment_edited_mid_flight_is_not_recorded(app_db, localized_source, configured_providers, fake_tts, run_job):
    src, segs = localized_source([(1000, 3000, "一")]); set_translations(app_db, segs, ["xin chào"])
    fake_tts.script(side_effect=lambda: patch_translated_text(app_db, segs[0].id, "chào bạn"))
    run_job(new_tts_job(app_db, src, refs=None).id)
    rep = check_voice_dependencies(app_db.connection(), src.id)
    assert rep.missing_segment_ids == [segs[0].id]
    assert list_voice_artifacts(app_db.connection(), [segs[0].id]) == []
    assert find_ready_artifact(app_db.connection(), src.project_id, producer_step="tts_raw",
                               producer_config_hash=raw_key_for(app_db, segs[0], "xin chào")) is not None
def test_tts_outcome_unknown_waits_for_review_and_does_not_continue(...): ...  # second segment never sent
def test_tts_spend_cap_waits_for_review(...): ...
def test_invalid_audio_marks_request_failed(...): ...       # fake returns b"garbage" -> TTS_AUDIO_INVALID; row failed
def test_missing_raw_file_is_marked_stale_and_regenerated(...): ...   # delete raw file between jobs -> artifact stale, new call
def test_retry_writes_new_attempt_directory_without_overwriting(...): ...   # attempt-1 files untouched after attempt 2
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_tts_handler.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.localization.tts_handler`.

- [ ] **Step 3: Implement** `voice_deps.py`, `tts_handler.py` and `create_tts_job` per the algorithm; register `JobKind.tts`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization/test_tts_handler.py tests/engine/localization/test_translate_handler.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/localization tests/engine/localization
git commit -m "feat(localization): add TTS job handler with raw/fitted caches, shortening and voice dependencies"
```

---

## Task 11: Translate and voice routes, startup wiring

**Files:**
- Modify: `engine/frameflow/api/routes/localization.py`, `engine/frameflow/api/schemas/localization.py`, `engine/frameflow/api/app.py` (append `install_localization` to `STARTUP_HOOKS`), `engine/frameflow/media/localization/jobs.py` (`install_localization`)
- Test: `tests/engine/localization/test_api_localization.py`

**Interfaces:**
- Consumes: `ProjectDep`, `DbDep`, `ContextDep`, `get_source_video_for_project`, `list_active_segments`, `enqueue_job`, `RevisionConflict`, `AcknowledgementRequired`, `ValidationFailed`, `find_outcome_unknown_job`, Tasks 7 and 10; `AppContext.keystore` (M2) and M2 `resolve_ffmpeg_tools`.
- Produces:

```python
class TranslateRequest(ApiModel):
    expected_editor_revision: int
    segment_ids: list[UUIDStr] | None = None
    scope: Literal["stale"] | None = None            # exactly one of segment_ids / scope
    acknowledge_possible_charge: bool = False
class VoiceRequest(ApiModel):
    expected_editor_revision: int
    segment_ids: list[UUIDStr]                       # [] = refit and reassemble only
    acknowledge_possible_charge: bool = False
class LocalizationJobCreated(ApiModel): job_id: str; segment_ids: list[str]
def install_localization(ctx: AppContext) -> None
    # STARTUP_HOOKS entry (R5). Configures the default runtime (keystore=ctx.keystore, default_registry(),
    # FfmpegAudioOps(resolve_ffmpeg_tools(ctx.settings))) only if none is configured, then register_localization_handlers();
    # a missing FFmpeg is reported by the tts handler as FFMPEG_UNAVAILABLE, not at startup
```

Route rules (both `status_code=202`, one transaction each):
1. Source via `get_source_video_for_project` → 404 `NOT_FOUND`.
2. `source.editor_revision != expected_editor_revision` → 409 `RevisionConflict(current_revision, current_active_extraction_id)` (read check; enqueue does not bump the revision).
3. No active extraction → 409 `DEPENDENCIES_STALE` (`affected_ids=[source_id]`). No `localization_settings`, or the referenced provider is not configured / has no key → 409 `PROVIDER_NOT_CONFIGURED`.
4. `segment_ids` not all active segments of the active extraction → 422 `VALIDATION_FAILED` (`field_errors["segment_ids"]`). Translate: both or neither of `segment_ids`/`scope` → 422. `scope="stale"` resolves now to active segments with `translation_status` in {pending, stale, context_stale}; empty → 422.
5. `find_outcome_unknown_job(conn, source_id, kind)` joins unresolved ledger rows (any attempt/job state, including cancelled). If present without `acknowledge_possible_charge` → 409 `ACKNOWLEDGEMENT_REQUIRED`. With the flag, acknowledge the enumerated existing request IDs via M1 `acknowledge_provider_requests` in the same create/enqueue transaction; never grant future blanket consent. The mandatory transmission-time guard in Task 3 still blocks any newer unresolved matching request, including one created after enqueue.
6. `create_translate_job` / `create_tts_job` with `SegmentRef`s carrying current content hashes, then `enqueue_job`; respond `{job_id, segment_ids}`. Completed jobs are never reopened; every call creates a new job.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/localization/test_api_localization.py
def test_retranslate_creates_new_job_each_time(api_client, project_headers, localized_source, configured_providers):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    body = {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]}
    a = api_client.post(f"/sources/{src.id}/translate", json=body, headers=project_headers)
    b = api_client.post(f"/sources/{src.id}/translate", json=body, headers=project_headers)
    assert a.status_code == b.status_code == 202 and a.json()["job_id"] != b.json()["job_id"]
    assert get_job(app_db.connection(), a.json()["job_id"]).state == "queued"
def test_scope_stale_includes_context_stale(...): ...          # statuses complete/context_stale/pending -> ids of the last two
def test_translate_revision_mismatch_is_409_with_current(...): ...   # details.current_revision == src.editor_revision
def test_translate_rejects_both_or_neither_selector_and_foreign_ids(...): ...   # 422 field_errors
def test_translate_without_provider_key_is_409_not_configured(...): ...
def test_translate_requires_ack_when_outcome_unknown_job_exists(...): ...  # 409 ACKNOWLEDGEMENT_REQUIRED; with flag -> 202
def test_voice_enqueues_tts_job_with_refs(...): ...            # job kind tts; input refs content hashes match segments
def test_voice_empty_ids_enqueues_refit_only_job(...): ...
def test_cross_project_source_is_404(api_client, make_project, localized_source, configured_providers): ...
def test_install_localization_keeps_existing_runtime_and_registers_handlers(app_context): ...
def test_install_localization_default_runtime_uses_app_keystore(app_context, keystore): ...   # with no runtime configured: current_localization_runtime().keystore is keystore
    # configured fake runtime survives install_localization(app_context); get_handler(JobKind.translate) and (JobKind.tts) resolve
def test_end_to_end_translate_then_voice_through_api_and_handlers(api_client, project_headers, localized_source,
                                                                 configured_providers, run_job):
    # POST translate -> run_job -> POST voice (all ids) -> run_job -> check_voice_dependencies(...).ready
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/localization/test_api_localization.py -v`
Expected: FAIL — 404/405 on `/sources/{id}/translate`.

- [ ] **Step 3: Implement** the schemas, both routes and `install_localization`; append it to `STARTUP_HOOKS`; regenerate TS types with `pnpm --filter desktop api:types`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/localization -v && make check`
Expected: all localization tests pass; `make check` passes (ruff, mypy strict, full engine suite, regenerated `schema.d.ts` committed).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow apps/desktop/src/lib/api/schema.d.ts tests/engine/localization
git commit -m "feat(api): add translate and voice routes and wire localization at startup"
```

---

## Produces for other milestones

| Consumer | Interface |
|---|---|
| M5 (chains, worker, render) | `create_translate_job(tx, *, source, segment_refs=None, next_job_id=None) -> Job`, `create_tts_job(...)` (created state; M5 links and enqueues); handlers registered for `JobKind.translate` / `JobKind.tts` via `install_localization`; `check_voice_dependencies(conn, source_video_id) -> VoiceDependencyReport` (`ready`, `voice_artifacts`, `missing_segment_ids`, `overflow_segment_ids`, `voice_track`) for render/preview-render enqueue and snapshot pinning; `voice_track_config_hash(segments, voices) -> str` (the `producer_config_hash` of voice_track artifacts) and `get_voice_track(conn, source_video_id) -> VoiceTrackRef | None` (R8); outcome expectations in "Additions to shared contract". |
| M7 (editor, preview) | `compute_context_stale_ids(before, after, *, n=CONTEXT_WINDOW_N) -> set[str]`, `SegmentKey`; `SUPPORTED_PROMPT_REVISIONS` and `TranslationProfile.speaking_rate_sps` for localization_settings validation; `check_voice_dependencies(...).voice_track` and `.voice_artifacts` (per-segment preview) for PreviewManifest; `VoiceTrackRef`, `get_voice_track`, and `mark_voice_track_stale(tx, source_video_id) -> None` called from the EditorDraft save (R8, R9). |
| M2 (presets) | `TranslationProfile.speaking_rate_sps`; provider IDs in presets reference `provider_settings.provider_id`. |
| M6 (settings UI) | `GET/PUT /settings/providers` (`ProviderSettingsPut`, `ProviderSettingsResponse`), `PUT/DELETE /settings/providers/{provider_id}/credential` (`ProviderCredentialPut`, `ProviderCredentialState`); `POST /sources/{id}/translate` (`TranslateRequest`), `POST /sources/{id}/voice` (`VoiceRequest`) → `LocalizationJobCreated`; error codes listed above. |

## Self-review

1. **Spec coverage (canonical Task 6):** protocols + typed errors → T2; one adapter with IDs/context/glossary/budget/structured output → T5–T6; exact ID validation → T5/T7; cache by complete semantic request + context_stale → T5/T7; voice settings persisted without secrets → T4; ProviderRequest flow, spend check, acknowledged retry, idempotency reuse → T3/T7; per-segment audio + source-time track + fence/content hash → T8/T10; separate raw/fitted caches with timing-only refit → T8/T10; four-step fitting with needs_review → T8/T10; no silent drop/overlap → T8; HTTP phase wrapper → T2. Test bullets: timeout before/after send (T3), crash before commit (T7), acknowledged retry (T7), spend cap (T3/T7), unknown price (T3), not_sent vs failed reservation (T3), DNS/connect/TLS vs after first byte (T2/T3), prepared → not_sent on startup (T3), re-translate new job (T11), context_stale after delete/split/merge (T5), rate limit (T3/T7), malformed response (T5/T7), partial success (T7), edited-segment rejection (T7/T10), late cancelled result (T7), gap borrow (T8), shortened needs_review (T10). Routes: exactly the four M4 route groups (T4, T11). Reconciliation: R3 job inputs (T1, T7, T10), R8 voice tracks (T1, T10), R10 keystore (T4, T11), R12 codes (Additions, T8), R13 migration 0006 (T1).
2. **Step scan:** every code step names files, signatures and pinned values; algorithm blocks only for the ledger, chunk planning, fitting and the two handlers.
3. **Type consistency:** `run_provider_call`/`record_provider_success`/`record_provider_failure`, `ProviderCallSpec`, `plan_fit`/`borrow_limit_for`/`fit_key`/`raw_tts_key`, `check_voice_dependencies`, `create_translate_job`/`create_tts_job`, `voice_track_config_hash`/`record_voice_track`/`get_voice_track` are used with identical signatures across T1, T3, T7, T8, T10, T11; M1, M2 (`KeyStore`, `FfmpegTools`, `FakeJobContext.start`) and M3 (`set_job_input`, `get_job_input`) names are used verbatim.
4. **Review Focus:** five items, each pinned by a named test in T3, T4, T7, T8 or T10.
5. **Proportion:** code blocks are tests, signatures and four algorithm sketches; no function bodies.
