"""Fakes and helpers for M3 model/extraction/separation tests."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest
from frameflow.db.connection import Database
from frameflow.domain.enums import JobKind, JobState
from frameflow.domain.types import new_id
from frameflow.errors import ModelDownloadFailed
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.media.models.catalog import ModelFile, ModelSpec
from frameflow.media.models.registry import ModelRegistry
from jobs_fakes import FakeJobContext


def _file(model_id: str, name: str, content: bytes) -> tuple[ModelFile, bytes]:
    return (
        ModelFile(
            rel_path=name,
            url=f"https://models.invalid/{model_id}/{name}",
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
        ),
        content,
    )


FAKE_FILES: dict[str, bytes] = {}


def _spec(model_id: str, area: str, backend: str, files: Iterable[tuple[str, bytes]]) -> ModelSpec:
    entries = []
    for name, content in files:
        f, data = _file(model_id, name, content)
        FAKE_FILES[f.url] = data
        entries.append(f)
    return ModelSpec(
        model_id=model_id,
        area=area,  # type: ignore[arg-type]
        backend=backend,
        version="1",
        files=tuple(entries),
        license="test-only",
        default=True,
    )


FAKE_CATALOG = (
    _spec(
        "fake-asr-1",
        "asr",
        "fake-asr",
        [("model.bin", b"asr-weights" * 10), ("vocab.txt", b"vocab")],
    ),
    _spec("fake-ocr-1", "ocr", "fake-ocr", [("model.onnx", b"ocr-weights" * 10)]),
    _spec("fake-sep-1", "separation", "fake-sep", [("htdemucs.th", b"sep-weights" * 10)]),
)


class FakeDownloader:
    def __init__(
        self, files: dict[str, bytes], corrupt: Iterable[str] = (), fail: Iterable[str] = ()
    ):
        self.files = files
        self.corrupt = set(corrupt)
        self.fail = set(fail)
        self.urls: list[str] = []
        self.before_fetch: Callable[[str], None] | None = None

    @classmethod
    def for_catalog(cls, catalog, *, corrupt=(), fail=()) -> FakeDownloader:
        files = {f.url: FAKE_FILES[f.url] for spec in catalog for f in spec.files}
        return cls(files, corrupt, fail)

    def fetch(self, url, dest, *, expected_size, cancel, progress):
        self.urls.append(url)
        if self.before_fetch:
            self.before_fetch(url)
        cancel.raise_if_cancelled()
        model_id = url.split("/")[3]
        if model_id in self.fail:
            raise ModelDownloadFailed("simulated network failure")
        data = self.files[url]
        if model_id in self.corrupt:
            data = bytes(reversed(data))
        Path(dest).write_bytes(data)
        progress(len(data))


class TripwireCancel(CancelToken):
    """Reports cancelled from the ``after``-th is_cancelled() check on."""

    def __init__(self, after: int) -> None:
        super().__init__()
        self.after = after
        self.calls = 0

    def is_cancelled(self) -> bool:
        self.calls += 1
        return self.calls >= self.after or super().is_cancelled()

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise JobCancelled()


def make_handler_ctx(db: Database, job, *, app_data_dir: Path, cancel: CancelToken | None = None):
    from frameflow.db.repositories.jobs import get_job

    if get_job(db.connection(), job.id).state == JobState.created:
        with db.transaction() as tx:
            enqueue_job(tx, job.id)
    ctx = FakeJobContext.start(db, job.id, app_data_dir=app_data_dir)
    if cancel is not None:
        ctx.cancel = cancel
    return ctx


def make_install_ctx(db: Database, model_id: str, *, app_data_dir: Path, registry: ModelRegistry):
    from frameflow.media.models.handler import enqueue_model_install

    with db.transaction() as tx:
        job = enqueue_model_install(tx, model_id, registry=registry)
    return make_handler_ctx(db, job, app_data_dir=app_data_dir)


def install_fake_model(registry: ModelRegistry, model_id: str, *, app_data_dir: Path) -> None:
    from frameflow.media.models.install import install_model

    ctx = make_install_ctx(registry.db, model_id, app_data_dir=app_data_dir, registry=registry)
    install_model(
        registry,
        model_id,
        ctx=ctx,
        downloader=FakeDownloader.for_catalog(FAKE_CATALOG),
        staging_dir=registry.models_dir / ".staging" / new_id(),
        cancel=CancelToken(),
        progress=lambda f: None,
        free_bytes=lambda p: 1 << 40,
    )
    from frameflow.domain.enums import JobAttemptState
    from frameflow.jobs.service import transition_job

    with registry.db.transaction() as tx:
        transition_job(tx, ctx.job.id, JobState.completed, attempt_state=JobAttemptState.completed)


@pytest.fixture
def fake_registry(app_db, sidecar_settings):
    return ModelRegistry(sidecar_settings.models_path, FAKE_CATALOG, db=app_db)


@pytest.fixture
def installed(fake_registry, app_data_dir):
    def install(*model_ids):
        for model_id in model_ids:
            install_fake_model(fake_registry, model_id, app_data_dir=app_data_dir)
        return fake_registry

    return install


__all__ = [
    "FAKE_CATALOG",
    "FakeDownloader",
    "JobKind",
    "TripwireCancel",
    "create_job",
    "fake_registry",
    "install_fake_model",
    "installed",
    "make_handler_ctx",
    "make_install_ctx",
]


# --- backend fakes (Task 4) ---

from frameflow.media.extraction.backends import (
    BackendRegistry,
    OcrResult,
    UsedModel,
)
from frameflow.media.separation.backends import SeparatedStems


class FakeOcrBackend:
    def __init__(self, results=(), *, spec=None):
        self.results = list(results)
        self.shapes: list[tuple[int, ...]] = []
        self.raw_shapes: list[tuple[int, ...]] = []
        self.used = UsedModel(
            "ocr", "fake-ocr", spec.model_id if spec else "fake-ocr-1", "1", "cpu"
        )

    def observe_raw(self, image):
        self.raw_shapes.append(tuple(image.shape[:2]))

    def recognize(self, image):
        self.shapes.append(tuple(image.shape))
        if not self.results:
            return OcrResult("", None)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


class FakeAsrBackend:
    def __init__(self, cues=(), *, spec=None, on_transcribe=None):
        self.cues = list(cues)
        self.on_transcribe = on_transcribe
        self.inputs: list[Path] = []
        self.used = UsedModel(
            "asr", "fake-asr", spec.model_id if spec else "fake-asr-1", "1", "cpu"
        )

    def transcribe(self, wav_16k_mono, *, language, cancel, progress):
        self.inputs.append(Path(wav_16k_mono))
        cancel.raise_if_cancelled()
        if self.on_transcribe is not None:
            self.on_transcribe()
        progress(1.0)
        return list(self.cues)


class FakeSeparationBackend:
    """Writes stems derived from the input; can drift in rate/length or truncate."""

    def __init__(self, *, sample_rate=44100, extra_frames=0, truncate_to=None, spec=None):
        self.sample_rate = sample_rate
        self.extra_frames = extra_frames
        self.truncate_to = truncate_to
        self.calls: list[Path] = []
        self.used = UsedModel(
            "separation", "fake-sep", spec.model_id if spec else "fake-sep-1", "1", "cpu"
        )

    def separate(self, wav, out_dir, *, cancel, progress):
        import wave

        self.calls.append(Path(wav))
        cancel.raise_if_cancelled()
        with wave.open(str(wav), "rb") as src:
            rate, frames = src.getframerate(), src.getnframes()
        seconds = frames / rate
        n = round(seconds * self.sample_rate) + self.extra_frames
        if self.truncate_to is not None:
            n = self.truncate_to
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stems = SeparatedStems(out_dir / "vocals.wav", out_dir / "background.wav")
        for path, level in ((stems.vocals, 1000), (stems.background, 2000)):
            with wave.open(str(path), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(self.sample_rate)
                sample = level.to_bytes(2, "little", signed=True) * 2
                w.writeframes(sample * n)
        progress(1.0)
        return stems


def fake_backends(*, ocr=None, asr=None, separation=None) -> BackendRegistry:
    """Backend ids fake-ocr / fake-asr / fake-sep matching FAKE_CATALOG."""
    reg = BackendRegistry()
    reg.register(
        "ocr", "fake-ocr", lambda spec, d, dev: ocr or FakeOcrBackend(spec=spec), import_name="json"
    )
    reg.register(
        "asr", "fake-asr", lambda spec, d, dev: asr or FakeAsrBackend(spec=spec), import_name="json"
    )
    reg.register(
        "separation",
        "fake-sep",
        lambda spec, d, dev: separation or FakeSeparationBackend(spec=spec),
        import_name="json",
    )
    return reg


# --- mode environment (Task 5) ---

from frameflow.domain.render import PinnedArtifact
from frameflow.media.extraction.inputs import ExtractJobInput
from frameflow.media.extraction.modes import ModeEnv
from frameflow.media.probe import probe_media
from media_helpers import plain_run


def extract_input(**overrides) -> ExtractJobInput:
    values = {
        "extraction_id": new_id(),
        "source_video_id": new_id(),
        "source_hash": "a" * 64,
        "config_revision": 1,
        "mode": "embedded",
        "region": None,
        "sample_fps": 2.0,
        "ocr_merge_gap_ms": 300,
        "asr_model_id": None,
        "ocr_model_id": None,
        "source_artifact": PinnedArtifact(artifact_id=new_id(), sha256="a" * 64),
        "asr_input_artifact": None,
        "asr_input_kind": None,
        "asr_audio_index": None,
        "asr_source_start_ms": 0,
        "models": {},
    }
    values.update(overrides)
    return ExtractJobInput(**values)


def mode_env(tools, clip, work_dir, *, probe=None, input=None, **overrides) -> ModeEnv:
    """ExtractJobInput field names in ``overrides`` go to the input; the rest to ModeEnv."""
    input_fields = {
        k: overrides.pop(k) for k in list(overrides) if k in ExtractJobInput.model_fields
    }
    if input is None:
        input = extract_input(**input_fields)
    elif input_fields:
        input = input.model_copy(update=input_fields)
    probe = probe or probe_media(tools.ffprobe, clip, run=plain_run)
    values = {
        "ffmpeg": tools.ffmpeg if tools else Path("/unused/ffmpeg"),
        "run": plain_run,
        "source_path": clip,
        "probe": probe,
        "work_dir": Path(work_dir),
        "input": input,
        "cancel": CancelToken(),
        "progress": lambda f, msg: None,
    }
    values.update(overrides)
    return ModeEnv(**values)


# --- extract handler setup (Task 8) ---

from dataclasses import dataclass as _dataclass

from frameflow.db.repositories.extractions import (
    get_extraction_config,
    upsert_extraction_config,
)
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.hashing import sha256_file
from frameflow.domain.job import Job
from frameflow.jobs.handlers import HandlerOutcome
from frameflow.media.extraction.handler import ExtractHandler
from frameflow.media.extraction.service import enqueue_extraction, prepare_extract_input


def register_source_file(
    app_db, project, source, data_path: Path, *, make_artifact, name="original.mp4"
):
    rel = f"sources/{source.id}/generations/{new_id()}/{name}"
    art = make_artifact(
        kind="source", rel_path=rel, content=data_path.read_bytes(), source_video_id=source.id
    )
    with app_db.transaction() as tx:
        return update_source_video(
            tx, source.id, source_status="downloaded", source_path=rel, source_hash=art.sha256
        )


def save_config(app_db, source_id, **fields):
    with app_db.transaction() as tx:
        old = get_extraction_config(tx.conn, source_id)
        base = (
            old.model_dump()
            if old
            else {"source_video_id": source_id, "revision": 0, "source_hash": None}
        )
        merged = {**base, **fields, "revision": base["revision"] + 1, "updated_at": tx.now_iso}
        return upsert_extraction_config(
            tx,
            ExtractionConfig.model_validate(merged),
            expected_revision=old.revision if old else None,
        )


def enqueue(app_db, source, *, registry, next_job_id=None, **config):
    """Save config (if given), prepare pins outside the transaction, then enqueue."""
    if config:
        save_config(app_db, source.id, **config)
    conn = app_db.connection()
    source = get_source_video(conn, source.id)
    cfg = get_extraction_config(conn, source.id)
    prepared = prepare_extract_input(conn, source, cfg, registry)
    with app_db.transaction() as tx:
        return enqueue_extraction(
            tx,
            source_video_id=source.id,
            expected_config_revision=cfg.revision,
            source_hash=source.source_hash,
            prepared_input=prepared,
            next_job_id=next_job_id,
        )


def apply_outcome_as_worker(db: Database, job_id: str, outcome: HandlerOutcome) -> Job:
    from frameflow.domain.enums import JobAttemptState
    from frameflow.jobs.service import transition_job

    attempt = {
        "completed": JobAttemptState.completed,
        "waiting_review": JobAttemptState.completed,
        "failed": JobAttemptState.failed,
    }[outcome.state]
    with db.transaction() as tx:
        return transition_job(
            tx,
            job_id,
            outcome.state,
            attempt_state=attempt,
            error_code=outcome.error_code,
            output_artifact_id=outcome.output_artifact_id,
        )


@_dataclass
class ExtractSetup:
    tools: object
    registry: ModelRegistry

    def handler(self, *, cues=(), asr=None, ocr=None, probe=None) -> ExtractHandler:
        kwargs = {
            "tools": self.tools,
            "registry": self.registry,
            "backends": fake_backends(asr=asr or FakeAsrBackend(cues), ocr=ocr),
        }
        if probe is not None:
            kwargs["probe"] = probe
        return ExtractHandler(**kwargs)


__all__ += [
    "ExtractSetup",
    "apply_outcome_as_worker",
    "enqueue",
    "register_source_file",
    "save_config",
    "sha256_file",
]
