"""Remove an installed local model: refuse while something may use it, then delete its files."""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

from frameflow.api.capabilities import ModelState
from frameflow.db.connection import Database
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.localization import get_provider_config
from frameflow.db.rows import decode
from frameflow.domain.enums import JobKind, JobState
from frameflow.domain.job import Job
from frameflow.domain.types import new_id
from frameflow.domain.voice_engine import ENGINE_MODEL_IDS, VoiceEngine
from frameflow.errors import ModelInUse, NotFound
from frameflow.media.local_resources import HeavyModelLease, local_resources
from frameflow.media.models.catalog import ModelArea, ModelSpec
from frameflow.media.models.registry import ModelRegistry
from frameflow.services.source_view import live_jobs

log = logging.getLogger(__name__)

_AREA_KIND: dict[ModelArea, JobKind] = {
    "ocr": JobKind.extract,
    "asr": JobKind.extract,
    "separation": JobKind.separate,
    "tts": JobKind.tts,
}


def _open_jobs(conn: sqlite3.Connection, kind: JobKind) -> list[Job]:
    """Jobs of ``kind`` that may still run, without the dead tails of stopped chains."""
    rows = conn.execute(
        "SELECT * FROM jobs WHERE kind=? AND state IN ('created','queued','running','waiting_review')"
        " ORDER BY created_at, id",
        (kind.value,),
    ).fetchall()
    jobs = [job for row in rows if (job := decode(Job, row)) is not None]
    waiting = {j.source_video_id for j in jobs if j.state == JobState.created}
    live = {
        j.id
        for source_id in waiting
        if source_id is not None
        for j in live_jobs(list_jobs(conn, source_video_id=source_id))
    }
    return [j for j in jobs if j.state != JobState.created or j.id in live]


def _pinned_id(value: object) -> str | None:
    model_id = value.get("model_id") if isinstance(value, dict) else None
    return model_id if isinstance(model_id, str) else None


def _may_use(conn: sqlite3.Connection, job: Job, spec: ModelSpec) -> bool:
    """False only when the job's frozen input proves that it uses another model (or none)."""
    value = get_job_input(conn, job.id) or {}
    if spec.area == "tts":
        engine = value.get("voice_engine")
        if engine not in {e.value for e in VoiceEngine}:
            return True
        used = {ENGINE_MODEL_IDS[VoiceEngine(engine)]}
        config = get_provider_config(conn, str(engine))
        if config is not None and config.model:
            used.add(config.model)
        frozen = value.get("voice_config")
        if isinstance(frozen, dict) and isinstance(frozen.get("model"), str):
            used.add(frozen["model"])
        return spec.model_id in used
    resolved = value.get("resolved_input")
    if spec.area == "separation":
        if isinstance(resolved, dict):
            return _pinned_id(resolved.get("model")) == spec.model_id
        return _pinned_id(value.get("request")) in (None, spec.model_id)
    models = resolved.get("models") if isinstance(resolved, dict) else None
    if isinstance(models, dict):
        return any(_pinned_id(m) == spec.model_id for m in models.values())
    return True  # a chain step that picks its model on its first attempt


def _require_unused(conn: sqlite3.Connection, spec: ModelSpec, lease: HeavyModelLease) -> None:
    for job in _open_jobs(conn, JobKind.model_install):
        if _pinned_id(get_job_input(conn, job.id)) in (None, spec.model_id):
            raise ModelInUse(
                "This model is being installed. Wait for the install to finish or cancel it.",
                model_id=spec.model_id,
                reason="installing",
                job_id=job.id,
            )
    for job in _open_jobs(conn, _AREA_KIND[spec.area]):
        if _may_use(conn, job, spec):
            raise ModelInUse(
                "An unfinished job may still need this model. Finish or cancel it, then remove "
                "the model.",
                model_id=spec.model_id,
                reason="job",
                job_id=job.id,
            )
    if conn.execute(
        "SELECT 1 FROM ai_runs WHERE state IN ('queued','running','waiting_job') LIMIT 1"
    ).fetchone():
        raise ModelInUse(
            "An AI run is in progress and may need this model. Remove the model when it ends.",
            model_id=spec.model_id,
            reason="ai_run",
        )
    # A cancelled job can still be inside its last native call.
    if lease.probe(_holds(spec)) == "busy":
        raise ModelInUse(
            "A model is still working. Try again in a moment.",
            model_id=spec.model_id,
            reason="loaded",
        )


def _holds(spec: ModelSpec) -> Callable[[str], bool]:
    """Matches the lease names that may stand for ``spec``. Voice engines hold theirs as
    ``<engine>:<model id>:<generation>[:cpu]``; the other areas name only the kind of work."""
    if spec.area == "tts":
        return lambda name: name.split(":")[1:2] == [spec.model_id]
    scope = "separation" if spec.area == "separation" else "extraction"
    return lambda name: name == scope


_REMOVED = "removed-"  # .staging/removed-<model id>.<unique id>


def _set_aside(models_dir: Path, model_id: str) -> tuple[Path, Path] | None:
    """Move ``<models_dir>/<model_id>`` (a link itself, never its target) into the staging
    directory in one step. Returns (old place, new place), or None when there is nothing."""
    directory = models_dir / model_id
    if model_id in ("", ".", "..") or directory.parent != models_dir or directory.name != model_id:
        raise NotFound("Unknown model")
    if not (directory.is_symlink() or directory.is_junction() or directory.exists()):
        return None
    target = models_dir / ".staging" / f"{_REMOVED}{model_id}.{new_id()}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(directory, target)
    except OSError as exc:
        log.warning("Could not move removed model %s aside (%s)", model_id, type(exc).__name__)
        raise ModelInUse(
            "The model's files are in use. Try again in a moment.",
            model_id=model_id,
            reason="loaded",
        ) from exc
    return directory, target


def _delete(target: Path) -> None:
    """Whatever cannot be deleted now is retried at startup (`clean_staging`)."""

    def left(_function: object, path: str, exc: BaseException) -> None:
        log.warning("Could not delete %s of a removed model (%s)", path, type(exc).__name__)

    if target.is_symlink() or target.is_junction():
        try:
            target.unlink()
        except OSError as exc:
            left(None, str(target), exc)
        return
    shutil.rmtree(target, onexc=left)


def clean_staging(models_dir: Path, db: Database) -> None:
    """At startup: drop what installs and removals left behind. A removal that was cut off before
    it was committed left the model active, so its files go back instead."""
    staging = models_dir / ".staging"
    leftovers: list[Path] = []
    # Under the write lock, as in `remove_model`: the API may be removing or installing models.
    with db.transaction() as tx:
        try:
            entries = list(staging.iterdir())
        except OSError:
            return
        active = {
            row["model_id"]: Path(row["generation_rel_path"]).relative_to(row["model_id"])
            for row in tx.conn.execute(
                "SELECT model_id, generation_rel_path FROM model_activations"
            )
        }
        for entry in entries:
            model_id = entry.name.removeprefix(_REMOVED).rpartition(".")[0]
            generation = active.get(model_id) if entry.name.startswith(_REMOVED) else None
            # An older removal of the same model holds other generations.
            if generation is None or not (entry / generation).exists():
                leftovers.append(entry)
            elif not os.path.lexists(models_dir / model_id):
                try:
                    os.replace(entry, models_dir / model_id)
                except OSError as exc:  # kept for the next start: this is the only copy
                    log.warning("Could not put model %s back (%s)", model_id, type(exc).__name__)
    for entry in leftovers:
        _delete(entry)


def remove_model(registry: ModelRegistry, model_id: str) -> ModelState:
    """Idempotent: removing a model that is not installed clears what is left of its files."""
    spec = registry.get_spec(model_id)
    lease = local_resources().lease
    # The files move aside while the write lock is held: no install or other job for the model can
    # be queued in between, and a model whose files cannot be moved stays installed.
    with registry.db.transaction() as tx:
        _require_unused(tx.conn, spec, lease)
        # The copy kept in memory holds the files open.
        if spec.area == "tts" and lease.probe(_holds(spec)) == "idle":
            lease.release(lease.resident)
        moved = _set_aside(registry.models_dir, model_id)
        if moved is not None:
            directory, target = moved
            tx.on_rollback(lambda: os.replace(target, directory))
        tx.conn.execute("DELETE FROM model_activations WHERE model_id=?", (model_id,))
    if moved is not None:
        _delete(moved[1])
    return registry.state(model_id)
