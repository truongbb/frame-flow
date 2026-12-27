"""Application-wide presets and their preset-owned assets (no project header)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Response, UploadFile
from fastapi.responses import FileResponse

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.presets import PresetAssetView, PresetUpdate
from frameflow.db.connection import Transaction
from frameflow.db.repositories.presets import (
    delete_preset,
    get_preset,
    get_preset_asset,
    insert_preset,
    insert_preset_asset,
    list_preset_assets,
    list_presets,
    update_preset,
)
from frameflow.db.repositories.voices import get_voice
from frameflow.domain.enums import PresetAssetKind
from frameflow.domain.preset import Preset, PresetAsset, PresetValue
from frameflow.domain.types import new_id
from frameflow.errors import ArtifactMissing, NotFound, ValidationFailed
from frameflow.media.assets import store_validated_upload
from frameflow.services.presets import preset_asset_file

router = APIRouter(tags=["presets"])

MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".ttc": "font/collection",
    ".wav": "audio/wav",
}


def _validate_asset_refs(
    tx: Transaction, value: PresetValue, previous: Preset | None = None
) -> None:
    errors: dict[str, list[str]] = {}
    spec = value.render_spec_defaults
    font = spec.subtitle_style.font_artifact_id
    if font is not None:
        asset = get_preset_asset(tx.conn, font)
        if asset is None or asset.kind != "font":
            errors["body.render_spec_defaults.subtitle_style.font_artifact_id"] = [
                "Unknown font asset"
            ]
    for i, mark in enumerate(spec.watermarks):
        if mark.font_artifact_id is not None:
            asset = get_preset_asset(tx.conn, mark.font_artifact_id)
            if asset is None or asset.kind != "font":
                errors[f"body.render_spec_defaults.watermarks.{i}.font_artifact_id"] = [
                    "Unknown font asset"
                ]
        if mark.image_artifact_id is None:
            continue
        asset = get_preset_asset(tx.conn, mark.image_artifact_id)
        if asset is None or asset.kind != "watermark":
            errors[f"body.render_spec_defaults.watermarks.{i}.image_artifact_id"] = [
                "Unknown watermark image"
            ]
    if spec.audio.music_artifact_id is not None:
        # Added music is a project file, and a trim belongs to one video.
        errors["body.render_spec_defaults.audio.music_artifact_id"] = [
            "Presets cannot hold added music"
        ]
    if spec.transform.trim_start_ms or spec.transform.trim_end_ms is not None:
        errors["body.render_spec_defaults.transform"] = ["Presets cannot hold a trim"]
    voice = value.voice
    # A dangling id left by an earlier delete must not block edits of other fields.
    unchanged = (
        previous is not None and previous.voice.reference_asset_id == voice.reference_asset_id
    )
    if (
        voice.reference_asset_id is not None
        and not unchanged
        and get_voice(tx.conn, voice.reference_asset_id) is None
    ):
        errors["body.voice.reference_asset_id"] = ["Unknown reference voice"]
    for name in ("reference_artifact_id", "reference_sha256", "reference_text"):
        if getattr(voice, name) is not None:
            # Project copies are made at batch intake; a preset names only its library asset.
            errors[f"body.voice.{name}"] = ["Set by batch intake; use reference_asset_id"]
    if errors:
        raise ValidationFailed("Unknown preset asset", field_errors=errors)


def _referenced(preset: Preset) -> set[str]:
    spec = preset.render_spec_defaults
    refs = {w.image_artifact_id for w in spec.watermarks if w.image_artifact_id}
    refs.update(w.font_artifact_id for w in spec.watermarks if w.font_artifact_id)
    if spec.subtitle_style.font_artifact_id:
        refs.add(spec.subtitle_style.font_artifact_id)
    return refs


@router.get("/presets", response_model=list[Preset], responses=ERROR_RESPONSES)
def presets(ctx: ContextDep) -> list[Preset]:
    return list_presets(ctx.db.connection())


@router.post("/presets", status_code=201, response_model=Preset, responses=ERROR_RESPONSES)
def create_preset(body: PresetValue, ctx: ContextDep) -> Preset:
    with ctx.db.transaction() as tx:
        _validate_asset_refs(tx, body)
        return insert_preset(
            tx,
            Preset(
                **body.model_dump(),
                id=new_id(),
                revision=1,
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )


@router.get("/presets/{preset_id}", response_model=Preset, responses=ERROR_RESPONSES)
def preset(preset_id: str, ctx: ContextDep) -> Preset:
    value = get_preset(ctx.db.connection(), preset_id)
    if value is None:
        raise NotFound("Preset not found")
    return value


@router.put("/presets/{preset_id}", response_model=Preset, responses=ERROR_RESPONSES)
def put_preset(preset_id: str, body: PresetUpdate, ctx: ContextDep) -> Preset:
    with ctx.db.transaction() as tx:
        previous = get_preset(tx.conn, preset_id)
        if previous is None:
            raise NotFound("Preset not found")
        _validate_asset_refs(tx, body.value, previous)
        return update_preset(
            tx, preset_id, expected_revision=body.expected_revision, value=body.value
        )


@router.delete("/presets/{preset_id}", status_code=204, responses=ERROR_RESPONSES)
def remove_preset(preset_id: str, ctx: ContextDep) -> Response:
    app_data = ctx.settings.app_data_dir
    with ctx.db.transaction() as tx:
        if get_preset(tx.conn, preset_id) is None:
            raise NotFound("Preset not found")
        freed = delete_preset(tx, preset_id)

        def unlink_files() -> None:
            for asset in freed:
                preset_asset_file(app_data, asset).unlink(missing_ok=True)

        tx.after_commit(unlink_files)
    return Response(status_code=204)


@router.post(
    "/presets/{preset_id}/assets",
    status_code=201,
    response_model=PresetAssetView,
    responses=ERROR_RESPONSES,
)
def upload_preset_asset(
    preset_id: str,
    kind: Annotated[Literal["watermark", "font", "voice_reference"], Form()],
    file: Annotated[UploadFile, File()],
    ctx: ContextDep,
    transcript: Annotated[str | None, Form(max_length=2000)] = None,
) -> PresetAssetView:
    if get_preset(ctx.db.connection(), preset_id) is None:
        raise NotFound("Preset not found")
    if kind == "voice_reference":
        raise ValidationFailed(
            "Reference voices live in the voice library; upload them with POST /voices",
            field_errors={"kind": ["Use the voice library (POST /voices) for reference voices"]},
        )
    if transcript is not None:
        raise ValidationFailed(
            "Only reference voices take a transcript",
            field_errors={"transcript": ["Reference voices are uploaded to POST /voices"]},
        )
    asset_id = new_id()
    directory = ctx.settings.app_data_dir / "presets" / preset_id / "assets"
    dest, validated = store_validated_upload(file.file, kind, directory, asset_id)
    try:
        with ctx.db.transaction() as tx:
            if get_preset(tx.conn, preset_id) is None:
                raise NotFound("Preset not found")
            return _view(
                ctx,
                insert_preset_asset(
                    tx,
                    PresetAsset(
                        id=asset_id,
                        owner_preset_id=preset_id,
                        kind=PresetAssetKind(kind),
                        rel_path=f"presets/{preset_id}/assets/{asset_id}{validated.ext}",
                        sha256=validated.sha256,
                        size_bytes=validated.size_bytes,
                        created_at=tx.now_iso,
                    ),
                ),
            )
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def _view(ctx: ContextDep, asset: PresetAsset) -> PresetAssetView:
    return PresetAssetView(**asset.model_dump(), needs_replacement=False)


@router.get(
    "/presets/{preset_id}/assets",
    response_model=list[PresetAssetView],
    responses=ERROR_RESPONSES,
)
def list_preset_assets_route(preset_id: str, ctx: ContextDep) -> list[PresetAssetView]:
    conn = ctx.db.connection()
    if get_preset(conn, preset_id) is None:
        raise NotFound("Preset not found")
    return [
        _view(ctx, asset)
        for asset in list_preset_assets(conn, preset_id)
        if asset.kind != PresetAssetKind.voice_reference
    ]


@router.get(
    "/presets/{preset_id}/assets/{asset_id}/content",
    response_class=FileResponse,
    responses=ERROR_RESPONSES,
)
def preset_asset_content(preset_id: str, asset_id: str, ctx: ContextDep) -> FileResponse:
    conn = ctx.db.connection()
    owner = get_preset(conn, preset_id)
    asset = get_preset_asset(conn, asset_id)
    if (
        owner is None
        or asset is None
        or (asset.owner_preset_id != preset_id and asset_id not in _referenced(owner))
    ):
        raise NotFound("Preset asset not found")
    root = (ctx.settings.app_data_dir / "presets").resolve()
    path = preset_asset_file(ctx.settings.app_data_dir, asset)
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ArtifactMissing("Preset asset file is missing") from None
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ArtifactMissing("Preset asset file is missing")
    if resolved.stat().st_size != asset.size_bytes:
        raise ArtifactMissing("Preset asset file changed")
    return FileResponse(
        resolved,
        media_type=MEDIA_TYPES.get(Path(asset.rel_path).suffix.lower(), "application/octet-stream"),
        headers={
            "ETag": f'"{asset.sha256}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
