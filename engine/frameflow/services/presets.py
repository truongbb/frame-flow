"""Freeze reusable presets into project-owned, immutable batch values."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Self

from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.batches import insert_batch
from frameflow.db.repositories.extractions import upsert_extraction_config
from frameflow.db.repositories.presets import get_preset
from frameflow.db.repositories.render_specs import upsert_render_spec
from frameflow.db.repositories.sources import set_localization_settings, update_source_video
from frameflow.db.repositories.voices import get_voice
from frameflow.domain.artifact import Artifact
from frameflow.domain.batch import Batch
from frameflow.domain.enums import ArtifactKind
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.hashing import sha256_file, sha256_json
from frameflow.domain.preset import LocalizationSettings, Preset, PresetAsset
from frameflow.domain.project import Project
from frameflow.domain.render import RenderSpec
from frameflow.domain.source import SourceVideo
from frameflow.domain.time import format_utc
from frameflow.domain.types import new_id
from frameflow.domain.voice import Voice
from frameflow.errors import (
    FrameFlowError,
    NotFound,
    PresetAssetCorrupt,
    RevisionConflict,
    ValidationFailed,
)
from frameflow.security.paths import (
    normalize_rel_path,
    resolve_existing_project_file,
    resolve_project_path,
)
from frameflow.services.library_materialize import (
    LibraryCopier,
    LibraryRead,
    expand_preset,
    load_preset_sources,
    verify_library_reads,
)

if TYPE_CHECKING:
    from frameflow.api.schemas.batches import VoiceOverride


def preset_asset_file(app_data_dir: Path, asset: PresetAsset) -> Path:
    return Path(app_data_dir) / normalize_rel_path(asset.rel_path)


def copy_preset_asset(
    app_data_dir: Path, project: Project, asset: PresetAsset
) -> tuple[str, str, Path]:
    """Copy a verified library asset into the project as ``assets/<new id><suffix>``.

    Returns ``(artifact_id, rel_path, dest)``; a failed copy leaves no file behind.
    """
    return copy_library_file(
        app_data_dir,
        project,
        rel_path=asset.rel_path,
        size_bytes=asset.size_bytes,
        sha256=asset.sha256,
    )


def copy_library_file(
    app_data_dir: Path, project: Project, *, rel_path: str, size_bytes: int, sha256: str
) -> tuple[str, str, Path]:
    """Verify a file under the app data dir against its size and hash, then copy it."""
    src = resolve_existing_project_file(app_data_dir, rel_path)
    if src.stat().st_size != size_bytes or sha256_file(src) != sha256:
        raise PresetAssetCorrupt("Preset asset hash mismatch")
    aid = new_id()
    rel = f"assets/{aid}{src.suffix}"
    dest = resolve_project_path(Path(project.root_path), rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Check again after mkdir, before opening either path.
    dest = resolve_project_path(Path(project.root_path), rel)
    tmp = dest.with_name(dest.name + ".tmp-" + new_id())
    reserved = False
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as output, src.open("rb") as source:
            shutil.copyfileobj(source, output)
            output.flush()
            os.fsync(output.fileno())
        reserve = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(reserve)
        reserved = True
        os.replace(tmp, dest)
        if sha256_file(dest) != sha256:
            raise PresetAssetCorrupt("Copied asset hash mismatch")
    except BaseException:
        if reserved:
            dest.unlink(missing_ok=True)
        raise
    finally:
        tmp.unlink(missing_ok=True)
    return aid, rel, dest


class PreparedFreeze:
    def __init__(
        self,
        preset_id: str,
        preset_revision: int,
        frozen: Preset,
        artifacts: list[Artifact],
        files: list[Path],
        *,
        voice_id: str | None = None,
        voice_sha256: str | None = None,
        voice_updated_at: str | None = None,
        library_reads: list[LibraryRead] | None = None,
    ) -> None:
        self.preset_id = preset_id
        self.preset_revision = preset_revision
        self.frozen = frozen
        self.artifacts = artifacts
        self.files = files
        # The library voice this freeze copied, as read at prepare time: commit re-reads it.
        self.voice_id = voice_id
        self.voice_sha256 = voice_sha256
        self.voice_updated_at = voice_updated_at
        # The library watermarks and subtitle style this freeze copied, as read at prepare time.
        self.library_reads = library_reads or []
        self.committed = False

    def mark_committed(self) -> None:
        self.committed = True

    def cleanup(self) -> None:
        if not self.committed:
            for file in self.files:
                file.unlink(missing_ok=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.cleanup()


def prepare_preset_freeze(
    db: Database,
    *,
    preset_id: str,
    project: Project,
    app_data_dir: Path,
    voice_override: VoiceOverride | None = None,
) -> PreparedFreeze:
    """Copy the preset's files (and its library items and voice) into the project.

    The frozen preset is a plain render spec: every watermark slot becomes a ``Watermark`` in
    ``render_spec_defaults.watermarks`` (slot order, disabled ones kept), the library style is
    merged into ``subtitle_style``, and ``watermark_slots`` and ``subtitle_style_id`` are cleared.

    ``voice_override`` replaces the preset's voice: ``None`` keeps it, ``voice_id=None`` drops
    it, and an id picks that voice from the library.
    """
    with db.read() as conn:
        preset = get_preset(conn, preset_id)
        if preset is None:
            raise NotFound("Preset not found")
        sources = load_preset_sources(conn, preset)
        voice_id = (
            preset.voice.reference_asset_id if voice_override is None else voice_override.voice_id
        )
        library_voice: Voice | None = None
        if voice_id is not None:
            library_voice = get_voice(conn, voice_id)
            if library_voice is None:
                raise ValidationFailed(
                    "Unknown voice",
                    field_errors={
                        "body.voice_override" if voice_override is not None else "voice": [
                            "unknown voice in the voice library"
                        ]
                    },
                )
    copier = LibraryCopier(
        db,
        app_data_dir,
        project,
        producer_step="preset_freeze",
        config={"preset_id": preset_id, "preset_revision": preset.revision},
        conflict_revision=preset.revision,
    )
    files = copier.files
    artifacts = copier.artifacts
    try:
        watermarks, style = expand_preset(preset, copier, sources)
        spec = preset.render_spec_defaults
        voice = preset.voice
        if library_voice is None:
            voice = voice.model_copy(update={"reference_asset_id": None})
        else:
            # The project copy replaces the library voice: synthesis never reads the voice
            # library, and the source carries the copy, its hash and its transcript.
            aid, rel, dest = _copy_voice(db, app_data_dir, project, library_voice, preset)
            files.append(dest)
            artifacts.append(
                Artifact(
                    id=aid,
                    project_id=project.id,
                    source_video_id=None,
                    kind=ArtifactKind.voice_reference,
                    path=rel,
                    sha256=library_voice.sha256,
                    size_bytes=library_voice.size_bytes,
                    producer_step="preset_freeze",
                    producer_config_hash=sha256_json(
                        {
                            "preset_id": preset_id,
                            "preset_revision": preset.revision,
                            "voice_id": library_voice.id,
                        }
                    ),
                    created_at=format_utc(db.clock.now()),
                )
            )
            voice = voice.model_copy(
                update={
                    "reference_asset_id": None,
                    "reference_artifact_id": aid,
                    "reference_sha256": library_voice.sha256,
                    "reference_text": library_voice.transcript,
                }
            )
        frozen = preset.model_copy(
            update={
                "render_spec_defaults": spec.model_copy(
                    update={"subtitle_style": style, "watermarks": watermarks}
                ),
                "voice": voice,
                "watermark_slots": None,
                "subtitle_style_id": None,
            },
            deep=True,
        )
        return PreparedFreeze(
            preset_id,
            preset.revision,
            frozen,
            artifacts,
            files,
            voice_id=library_voice.id if library_voice else None,
            voice_sha256=library_voice.sha256 if library_voice else None,
            voice_updated_at=library_voice.updated_at if library_voice else None,
            library_reads=copier.reads,
        )
    except BaseException:
        for file in files:
            file.unlink(missing_ok=True)
        raise


def _copy_voice(
    db: Database, app_data_dir: Path, project: Project, voice: Voice, preset: Preset
) -> tuple[str, str, Path]:
    from frameflow.services.voices import copy_library_voice

    try:
        return copy_library_voice(app_data_dir, project, voice)
    except (FrameFlowError, OSError):
        # A voice deleted while its file was being copied is a conflict, not a broken file.
        if get_voice(db.connection(), voice.id) is None:
            raise RevisionConflict(current_revision=preset.revision) from None
        raise


def commit_preset_freeze(tx: Transaction, prepared: PreparedFreeze) -> Preset:
    tx.after_commit(prepared.mark_committed)
    current = get_preset(tx.conn, prepared.preset_id)
    if current is None:
        raise NotFound("Preset not found")
    if current.revision != prepared.preset_revision:
        raise RevisionConflict(current_revision=current.revision)
    if prepared.voice_id is not None:
        voice = get_voice(tx.conn, prepared.voice_id)
        if (
            voice is None
            or voice.sha256 != prepared.voice_sha256
            or voice.updated_at != prepared.voice_updated_at
        ):
            raise RevisionConflict(current_revision=current.revision)
    verify_library_reads(tx.conn, prepared.library_reads, conflict_revision=current.revision)
    for artifact in prepared.artifacts:
        insert_artifact(tx, artifact)
    return prepared.frozen


def create_batch(
    tx: Transaction,
    *,
    project: Project,
    input_count: int,
    prepared: PreparedFreeze | None,
    name: str | None = None,
) -> Batch:
    frozen = commit_preset_freeze(tx, prepared) if prepared else None
    batch = Batch(
        id=new_id(),
        project_id=project.id,
        name=(name or "").strip()
        or f"Batch {tx.conn.execute('SELECT COUNT(*)+1 FROM batches WHERE project_id=?', (project.id,)).fetchone()[0]}",
        preset_id=prepared.preset_id if prepared else None,
        preset_revision=prepared.preset_revision if prepared else None,
        applied_preset=frozen,
        input_count=input_count,
        created_at=tx.now_iso,
    )
    return insert_batch(tx, batch)


def seed_source_from_batch(tx: Transaction, *, source: SourceVideo, batch: Batch) -> SourceVideo:
    if batch.applied_preset is None:
        return source
    preset = batch.applied_preset
    config = ExtractionConfig(
        source_video_id=source.id,
        revision=1,
        **preset.extraction_defaults.model_dump(),
        source_hash=source.source_hash,
        updated_at=tx.now_iso,
    )
    upsert_extraction_config(tx, config, expected_revision=None)
    upsert_render_spec(
        tx,
        RenderSpec(
            id=new_id(),
            source_video_id=source.id,
            revision=source.editor_revision,
            value=preset.render_spec_defaults,
            updated_at=tx.now_iso,
        ),
    )
    update_source_video(
        tx, source.id, preset_id=batch.preset_id, preset_revision=batch.preset_revision
    )
    return set_localization_settings(
        tx,
        source.id,
        LocalizationSettings(
            voice=preset.voice,
            translation_profile=preset.translation_profile,
            fitting=preset.fitting,
        ),
    )
