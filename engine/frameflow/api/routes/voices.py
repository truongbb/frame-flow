"""The app-wide voice library: reference voices that presets and videos choose from."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile
from fastapi.responses import FileResponse

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.voices import VoiceUpdate, VoiceView
from frameflow.db.repositories.presets import list_presets
from frameflow.db.repositories.voices import (
    delete_voice,
    get_voice,
    insert_voice,
    list_voices,
    update_voice,
)
from frameflow.domain.types import new_id
from frameflow.domain.voice import Voice
from frameflow.errors import ArtifactMissing, NotFound, ValidationFailed
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.media.voice_reference import (
    clean_transcript,
    reference_is_usable,
    store_reference_upload,
)
from frameflow.services.voices import safe_voice_file, voice_duration_ms

router = APIRouter(tags=["voices"])

NAME_MAX = 120


def _view(ctx: ContextDep, voice: Voice, used_by: list[str]) -> VoiceView:
    path = safe_voice_file(ctx.settings.app_data_dir, voice)
    return VoiceView(
        id=voice.id,
        name=voice.name,
        transcript=voice.transcript,
        sha256=voice.sha256,
        duration_ms=None if path is None else voice_duration_ms(path),
        needs_replacement=path is None or not reference_is_usable(path),
        used_by=used_by,
        created_at=voice.created_at,
        updated_at=voice.updated_at,
    )


def _used_by(ctx: ContextDep) -> dict[str, list[str]]:
    names: dict[str, list[str]] = {}
    for preset in list_presets(ctx.db.connection()):
        ref = preset.voice.reference_asset_id
        if ref is not None:
            names.setdefault(ref, []).append(preset.name)
    return names


def _clean_name(value: str) -> str:
    name = value.strip()
    # SQLite's length() stops at a NUL, so the table would refuse the name.
    if not name or len(name) > NAME_MAX or "\0" in name:
        raise ValidationFailed(
            "The voice name is invalid",
            field_errors={"name": [f"1 to {NAME_MAX} characters"]},
        )
    return name


@router.get("/voices", response_model=list[VoiceView], responses=ERROR_RESPONSES)
def voices(ctx: ContextDep) -> list[VoiceView]:
    used = _used_by(ctx)
    return [_view(ctx, v, used.get(v.id, [])) for v in list_voices(ctx.db.connection())]


@router.post("/voices", status_code=201, response_model=VoiceView, responses=ERROR_RESPONSES)
def upload_voice(
    name: Annotated[str, Form()],
    transcript: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    ctx: ContextDep,
) -> VoiceView:
    """FFmpeg probe (3-15 s), stored as a 24 kHz mono PCM16 WAV at ``voices/<id>.wav``."""
    clean_name = _clean_name(name)
    voice_id = new_id()
    directory = ctx.settings.app_data_dir / "voices"
    stored = store_reference_upload(
        file.file, transcript, directory, voice_id, resolve_ffmpeg_tools(ctx.settings)
    )
    try:
        with ctx.db.transaction() as tx:
            voice = insert_voice(
                tx,
                Voice(
                    id=voice_id,
                    name=clean_name,
                    rel_path=f"voices/{voice_id}.wav",
                    sha256=stored.sha256,
                    size_bytes=stored.size_bytes,
                    transcript=stored.transcript,
                    created_at=tx.now_iso,
                    updated_at=tx.now_iso,
                ),
            )
    except BaseException:
        stored.path.unlink(missing_ok=True)
        raise
    return _view(ctx, voice, [])


@router.put("/voices/{voice_id}", response_model=VoiceView, responses=ERROR_RESPONSES)
def put_voice(voice_id: str, body: VoiceUpdate, ctx: ContextDep) -> VoiceView:
    name, transcript = _clean_name(body.name), clean_transcript(body.transcript)
    with ctx.db.transaction() as tx:
        if get_voice(tx.conn, voice_id) is None:
            raise NotFound("Voice not found")
        voice = update_voice(tx, voice_id, name=name, transcript=transcript)
    return _view(ctx, voice, _used_by(ctx).get(voice.id, []))


@router.delete("/voices/{voice_id}", status_code=204, responses=ERROR_RESPONSES)
def remove_voice(voice_id: str, ctx: ContextDep) -> Response:
    app_data = ctx.settings.app_data_dir
    with ctx.db.transaction() as tx:
        if get_voice(tx.conn, voice_id) is None:
            raise NotFound("Voice not found")
        voice = delete_voice(tx, voice_id)

        def unlink_file() -> None:
            path = safe_voice_file(app_data, voice)
            if path is not None:
                path.unlink(missing_ok=True)

        tx.after_commit(unlink_file)
    return Response(status_code=204)


@router.get("/voices/{voice_id}/content", response_class=FileResponse, responses=ERROR_RESPONSES)
def voice_content(voice_id: str, ctx: ContextDep) -> FileResponse:
    voice = get_voice(ctx.db.connection(), voice_id)
    if voice is None:
        raise NotFound("Voice not found")
    resolved = safe_voice_file(ctx.settings.app_data_dir, voice)
    if resolved is None or not resolved.is_file():
        raise ArtifactMissing("Voice file is missing")
    if resolved.stat().st_size != voice.size_bytes:
        raise ArtifactMissing("Voice file changed")
    return FileResponse(
        resolved,
        media_type="audio/wav",
        headers={
            "ETag": f'"{voice.sha256}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
