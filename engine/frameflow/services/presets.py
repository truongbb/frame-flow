"""Freeze reusable presets into project-owned, immutable batch values."""

import os
import shutil
from pathlib import Path
from types import TracebackType
from typing import Self

from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.batches import insert_batch
from frameflow.db.repositories.extractions import upsert_extraction_config
from frameflow.db.repositories.presets import get_preset, get_preset_asset
from frameflow.db.repositories.render_specs import upsert_render_spec
from frameflow.db.repositories.sources import set_localization_settings, update_source_video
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
from frameflow.errors import NotFound, PresetAssetCorrupt, RevisionConflict, ValidationFailed
from frameflow.security.paths import (
    normalize_rel_path,
    resolve_existing_project_file,
    resolve_project_path,
)


def preset_asset_file(app_data_dir: Path, asset: PresetAsset) -> Path:
    return Path(app_data_dir) / normalize_rel_path(asset.rel_path)


def copy_preset_asset(
    app_data_dir: Path, project: Project, asset: PresetAsset
) -> tuple[str, str, Path]:
    """Copy a verified library asset into the project as ``assets/<new id><suffix>``.

    Returns ``(artifact_id, rel_path, dest)``; a failed copy leaves no file behind.
    """
    return copy_library_file(
        app_data_dir, project, rel_path=asset.rel_path, size_bytes=asset.size_bytes,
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
    ) -> None:
        self.preset_id = preset_id
        self.preset_revision = preset_revision
        self.frozen = frozen
        self.artifacts = artifacts
        self.files = files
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
    db: Database, *, preset_id: str, project: Project, app_data_dir: Path
) -> PreparedFreeze:
    with db.read() as conn:
        preset = get_preset(conn, preset_id)
        if preset is None:
            raise NotFound("Preset not found")
        value = preset.render_spec_defaults
        refs: list[tuple[str, str]] = []
        if value.subtitle_style.font_artifact_id:
            refs.append((value.subtitle_style.font_artifact_id, "font"))
        refs.extend(
            (w.image_artifact_id, "watermark") for w in value.watermarks if w.image_artifact_id
        )
        if preset.voice.reference_asset_id:
            refs.append((preset.voice.reference_asset_id, "voice_reference"))
        assets = []
        seen = set()
        for aid, kind in refs:
            asset = get_preset_asset(conn, aid)
            if asset is None or asset.kind != kind:
                raise ValidationFailed(
                    "Unknown or incorrect preset asset",
                    field_errors={
                        "voice" if kind == "voice_reference" else "render_spec_defaults": [
                            "unknown preset asset or wrong kind"
                        ]
                    },
                )
            if aid not in seen:
                assets.append(asset)
                seen.add(aid)
    files: list[Path] = []
    artifacts: list[Artifact] = []
    remap: dict[str, str] = {}
    try:
        for asset in assets:
            aid, rel, dest = copy_preset_asset(app_data_dir, project, asset)
            files.append(dest)
            remap[asset.id] = aid
            artifacts.append(
                Artifact(
                    id=aid,
                    project_id=project.id,
                    source_video_id=None,
                    kind=ArtifactKind(asset.kind.value),
                    path=rel,
                    sha256=asset.sha256,
                    size_bytes=asset.size_bytes,
                    producer_step="preset_freeze",
                    producer_config_hash=sha256_json(
                        {
                            "preset_id": preset_id,
                            "preset_revision": preset.revision,
                            "preset_asset_id": asset.id,
                        }
                    ),
                    created_at=format_utc(db.clock.now()),
                )
            )
        spec = preset.render_spec_defaults
        style = spec.subtitle_style
        if style.font_artifact_id is not None:
            style = style.model_copy(update={"font_artifact_id": remap[style.font_artifact_id]})
        watermarks = [
            w.model_copy(update={"image_artifact_id": remap[w.image_artifact_id]})
            if w.image_artifact_id
            else w
            for w in spec.watermarks
        ]
        voice = preset.voice
        if voice.reference_asset_id is not None:
            # The project copy replaces the library asset: synthesis never reads the preset
            # library, and the source carries the copy, its hash and its transcript.
            asset = next(a for a in assets if a.id == voice.reference_asset_id)
            voice = voice.model_copy(
                update={
                    "reference_asset_id": None,
                    "reference_artifact_id": remap[asset.id],
                    "reference_sha256": asset.sha256,
                    "reference_text": asset.transcript,
                }
            )
        frozen = preset.model_copy(
            update={
                "render_spec_defaults": spec.model_copy(
                    update={"subtitle_style": style, "watermarks": watermarks}
                ),
                "voice": voice,
            },
            deep=True,
        )
        return PreparedFreeze(preset_id, preset.revision, frozen, artifacts, files)
    except BaseException:
        for file in files:
            file.unlink(missing_ok=True)
        raise


def commit_preset_freeze(tx: Transaction, prepared: PreparedFreeze) -> Preset:
    tx.after_commit(prepared.mark_committed)
    current = get_preset(tx.conn, prepared.preset_id)
    if current is None:
        raise NotFound("Preset not found")
    if current.revision != prepared.preset_revision:
        raise RevisionConflict(current_revision=current.revision)
    for artifact in prepared.artifacts:
        insert_artifact(tx, artifact)
    return prepared.frozen


def create_batch(
    tx: Transaction, *, project: Project, input_count: int, prepared: PreparedFreeze | None,
    name: str | None = None,
) -> Batch:
    frozen = commit_preset_freeze(tx, prepared) if prepared else None
    batch = Batch(
        id=new_id(),
        project_id=project.id,
        name=(name or "").strip() or f"Batch {tx.conn.execute('SELECT COUNT(*)+1 FROM batches WHERE project_id=?', (project.id,)).fetchone()[0]}",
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
