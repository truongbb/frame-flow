"""Batch intake: parse every input independently, dedupe, freeze the preset, seed sources."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from frameflow.db.connection import Database
from frameflow.db.repositories.presets import get_default_preset
from frameflow.db.repositories.sources import (
    find_duplicate_source,
    find_source_by_ref,
    insert_source_video,
)
from frameflow.domain.batch import Batch
from frameflow.domain.enums import Platform, SourceStatus
from frameflow.domain.project import Project
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.errors import ErrorCode, SourceReferenceInvalid, ValidationFailed
from frameflow.media.sources.base import SourceInput, SourceReference, parse_source_input
from frameflow.services.presets import (
    PreparedFreeze,
    create_batch,
    prepare_preset_freeze,
    seed_source_from_batch,
)

if TYPE_CHECKING:
    from frameflow.api.schemas.batches import VoiceOverride


@dataclass(frozen=True)
class IntakeItemResult:
    index: int
    outcome: Literal["created", "duplicate", "rejected"]
    source_id: str | None
    existing_source_id: str | None
    error_code: ErrorCode | None
    message: str | None


@dataclass(frozen=True)
class IntakeResult:
    batch: Batch
    items: list[IntakeItemResult]


def _dedupe_key(ref: SourceReference) -> tuple[str, str]:
    return (ref.platform.value, ref.platform_source_id or ref.source_ref)


def create_batch_from_inputs(
    db: Database,
    *,
    project: Project,
    inputs: list[SourceInput],
    preset_id: str | None,
    use_default_preset: bool = True,
    app_data_dir: Path,
    disabled_platforms: frozenset[Platform],
    name: str | None = None,
    voice_override: VoiceOverride | None = None,
) -> IntakeResult:
    if preset_id is None and use_default_preset:
        default = get_default_preset(db.connection())
        preset_id = default.id if default else None
    if voice_override is not None and not preset_id:
        raise ValidationFailed(
            "A voice can only be overridden together with a preset",
            field_errors={"body.voice_override": ["needs a preset_id"]},
        )
    refs: dict[int, SourceReference] = {}
    items: dict[int, IntakeItemResult] = {}
    first_of: dict[tuple[str, str], int] = {}
    for index, item in enumerate(inputs):
        try:
            ref = parse_source_input(item, disabled=disabled_platforms)
        except SourceReferenceInvalid as exc:
            items[index] = IntakeItemResult(
                index, "rejected", None, None, ErrorCode.SOURCE_REFERENCE_INVALID, exc.message
            )
            continue
        key = _dedupe_key(ref)
        if key in first_of:
            items[index] = IntakeItemResult(
                index, "duplicate", None, None, ErrorCode.DUPLICATE_SOURCE, "Repeated in this batch"
            )
            continue
        first_of[key] = index
        refs[index] = ref
    freeze: PreparedFreeze | nullcontext[None]
    freeze = (
        prepare_preset_freeze(
            db,
            preset_id=preset_id,
            project=project,
            app_data_dir=app_data_dir,
            voice_override=voice_override,
        )
        if preset_id
        else nullcontext(None)
    )
    with freeze as prepared, db.transaction() as tx:
        accepted: list[int] = []
        for index, ref in sorted(refs.items()):
            existing: SourceVideo | None = None
            if ref.platform_source_id:
                existing = find_duplicate_source(
                    tx.conn,
                    project.id,
                    platform=ref.platform,
                    platform_source_id=ref.platform_source_id,
                    source_hash=None,
                )
            if existing is None:
                existing = find_source_by_ref(
                    tx.conn, project.id, platform=ref.platform, source_ref=ref.source_ref
                )
            if existing is not None:
                items[index] = IntakeItemResult(
                    index,
                    "duplicate",
                    None,
                    existing.id,
                    ErrorCode.DUPLICATE_SOURCE,
                    "Already in this project",
                )
            else:
                accepted.append(index)
        if not accepted:
            ordered = [items[i] for i in sorted(items)]
            raise ValidationFailed(
                "No new sources to import",
                field_errors={
                    f"body.inputs.{r.index}": [r.message or "Rejected"]
                    for r in ordered
                    if r.outcome == "rejected"
                },
                details={
                    "items": [
                        {
                            "index": r.index,
                            "outcome": r.outcome,
                            "existing_source_id": r.existing_source_id,
                            "error_code": r.error_code,
                            "message": r.message,
                        }
                        for r in ordered
                    ]
                },
            )
        batch = create_batch(
            tx,
            project=project,
            input_count=len(accepted),
            prepared=prepared if isinstance(prepared, PreparedFreeze) else None,
            name=name,
        )
        for index in accepted:
            ref = refs[index]
            source = insert_source_video(
                tx,
                SourceVideo(
                    id=new_id(),
                    batch_id=batch.id,
                    project_id=project.id,
                    platform=ref.platform,
                    source_ref=ref.source_ref,
                    platform_source_id=ref.platform_source_id,
                    source_status=SourceStatus.queued,
                    editor_revision=1,
                    created_at=tx.now_iso,
                    updated_at=tx.now_iso,
                ),
            )
            seed_source_from_batch(tx, source=source, batch=batch)
            items[index] = IntakeItemResult(index, "created", source.id, None, None, None)
    # A repeat within the request points at the source created for its first occurrence.
    for index, result in list(items.items()):
        if result.outcome == "duplicate" and result.existing_source_id is None:
            ref = parse_source_input(inputs[index], disabled=disabled_platforms)
            first = items[first_of[_dedupe_key(ref)]]
            items[index] = IntakeItemResult(
                index,
                "duplicate",
                None,
                first.source_id or first.existing_source_id,
                ErrorCode.DUPLICATE_SOURCE,
                result.message,
            )
    return IntakeResult(batch, [items[i] for i in sorted(items)])
