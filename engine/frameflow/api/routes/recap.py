from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import Field

from frameflow.api.deletion import delete_recap_from_context, delete_recap_item_from_context
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.schemas.common import ApiModel
from frameflow.api.schemas.recap import (
    RecapItemResponse,
    RecapJobResponse,
    RecapProjectResponse,
    RecapSceneResponse,
    RecapScriptResponse,
    RecapTranscriptCue,
)
from frameflow.db.repositories.recap import (
    create_recap_project,
    get_recap_project_for_project,
    list_recap_items,
    list_recap_projects,
)
from frameflow.db.rows import decode
from frameflow.domain.project import Project
from frameflow.domain.recap import (
    RecapArtifact,
    RecapJob,
    RecapNarration,
    RecapProject,
    RecapScript,
    RecapTimeline,
)
from frameflow.domain.time import format_utc
from frameflow.domain.types import new_id
from frameflow.errors import (
    FrameFlowError,
    NotFound,
    PathOutsideProject,
    SourceReferenceInvalid,
    ValidationFailed,
)
from frameflow.media.sources.services import get_source_services
from frameflow.services.recap.assembly import latest_timeline, queue_assembly, save_timeline
from frameflow.services.recap.audio_mix import MixOptions, MixSpec, mix_for_item, save_mix
from frameflow.services.recap.ingest import import_local_video, import_video_url
from frameflow.services.recap.jobs import require_enabled
from frameflow.services.recap.narration import (
    NarrationRequest,
    RecapVoice,
    current_narration,
    list_recap_voices,
    preview_narration,
    synthesize_narration,
)
from frameflow.services.recap.render import queue_clip, verified_file


def require_recap_mutation(request: Request, ctx: ContextDep) -> None:
    # Cancellation is rollback control and remains available after rollout disable.
    if request.method == "POST" and request.url.path.endswith(("/cancel", "/pause")):
        return
    if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
        require_enabled(ctx)


router = APIRouter(tags=["recap"], dependencies=[Depends(require_recap_mutation)])


def job_response(job: RecapJob) -> RecapJobResponse:
    return RecapJobResponse.model_validate(job.model_dump(mode="json"))


def script_response(script: Any) -> RecapScriptResponse:
    return RecapScriptResponse.model_validate(script.model_dump(mode="json"))


class CreateRecap(ApiModel):
    name: str = "AI Recap"
    language: str = "vi"
    rights_acknowledged: bool = False
    ai_connection_id: str | None = None


class TimelineRequest(ApiModel):
    item_order: list[str]

    expected_version: int | None = None


class AssembleRequest(ApiModel):
    timeline_version: int = Field(ge=1)


class RenderRequest(ApiModel):
    narration_id: str


class ImportRequest(ApiModel):
    path: str | None = None
    url: str | None = None
    urls: str | None = None
    rights_acknowledged: bool = False


def _recap(ctx: ContextDep, project: Project, rid: str) -> RecapProject:
    r = get_recap_project_for_project(ctx.db.connection(), project.id, rid)
    if r is None:
        raise NotFound("Recap project not found")
    return r


@router.get("/projects/{project_id}/recap/voices")
def voices(project_id: str, project: ProjectDep, ctx: ContextDep) -> list[RecapVoice]:
    if project_id != project.id:
        raise NotFound("Project not found")
    return list_recap_voices(project, ctx=ctx)


_ITEM = "/projects/{project_id}/recap/{recap_id}/items/{item_id}"


def _require_item(
    ctx: ContextDep, project_id: str, project: Project, recap_id: str, item_id: str
) -> None:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    if (
        not ctx.db.connection()
        .execute("SELECT 1 FROM recap_items WHERE id=? AND recap_project_id=?", (item_id, recap_id))
        .fetchone()
    ):
        raise NotFound("Recap item not found")


@router.post(_ITEM + "/narration/preview", status_code=202, response_model=RecapJobResponse)
def narration_preview(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    item_id: str,
    body: NarrationRequest,
) -> RecapJobResponse:
    _require_item(ctx, project_id, project, recap_id, item_id)
    return job_response(preview_narration(item_id, body.script_id, body.voice_id, body, ctx=ctx))


@router.post(_ITEM + "/narration", status_code=202, response_model=RecapJobResponse)
def narration(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    item_id: str,
    body: NarrationRequest,
) -> RecapJobResponse:
    _require_item(ctx, project_id, project, recap_id, item_id)
    return job_response(synthesize_narration(item_id, body.script_id, body.voice_id, body, ctx=ctx))


@router.put(_ITEM + "/mix")
def mix(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    item_id: str,
    body: MixOptions,
) -> MixSpec:
    _require_item(ctx, project_id, project, recap_id, item_id)
    return save_mix(ctx, recap_id, item_id, body)


@router.get(_ITEM + "/script", response_model=RecapScriptResponse)
def current_script(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str
) -> RecapScriptResponse:
    _require_item(ctx, project_id, project, recap_id, item_id)
    row = (
        ctx.db.connection()
        .execute(
            "SELECT * FROM recap_scripts WHERE recap_item_id=? ORDER BY version DESC LIMIT 1",
            (item_id,),
        )
        .fetchone()
    )
    script = decode(RecapScript, row)
    if script is None:
        raise NotFound("Script not found")
    return script_response(script)


@router.get(_ITEM + "/mix", response_model=MixSpec)
def get_mix(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str
) -> MixSpec:
    _require_item(ctx, project_id, project, recap_id, item_id)
    return mix_for_item(ctx.db.connection(), recap_id, item_id)


@router.get(_ITEM + "/narration")
def get_narration(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str
) -> RecapNarration:
    _require_item(ctx, project_id, project, recap_id, item_id)
    return current_narration(ctx, item_id)


@router.get("/projects/{project_id}/recap", response_model=list[RecapProjectResponse])
def list_recaps(project_id: str, project: ProjectDep, ctx: ContextDep) -> list[RecapProject]:
    if project_id != project.id:
        raise NotFound("Project not found")
    return list_recap_projects(ctx.db.connection(), project.id)


@router.post("/projects/{project_id}/recap", response_model=RecapProject, status_code=201)
def create(
    project_id: str, project: ProjectDep, ctx: ContextDep, body: CreateRecap
) -> RecapProject:
    if project_id != project.id:
        raise NotFound("Project not found")
    now = format_utc(ctx.clock.now())
    settings: dict[str, Any] = {"rights_acknowledged": body.rights_acknowledged}
    if body.ai_connection_id:
        settings["ai_connection_id"] = body.ai_connection_id
    r = RecapProject(
        id=new_id(),
        project_id=project.id,
        name=body.name,
        language=body.language,
        settings=settings,
        created_at=now,
        updated_at=now,
    )
    with ctx.db.transaction() as tx:
        return create_recap_project(tx, r)


@router.get("/projects/{project_id}/recap/{recap_id}", response_model=RecapProject)
def get(project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str) -> RecapProject:
    if project_id != project.id:
        raise NotFound("Project not found")
    return _recap(ctx, project, recap_id)


@router.get("/projects/{project_id}/recap/{recap_id}/items", response_model=list[RecapItemResponse])
def items(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str
) -> list[RecapItemResponse]:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    return [
        RecapItemResponse.model_validate(item.model_dump(mode="json"))
        for item in list_recap_items(ctx.db.connection(), project.id, recap_id)
    ]


@router.post(
    "/projects/{project_id}/recap/{recap_id}/items/import",
    response_model=list[RecapItemResponse | dict[str, Any]],
)
def import_items(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, body: ImportRequest
) -> list[Any]:
    if project_id != project.id:
        raise NotFound("Project not found")
    r = _recap(ctx, project, recap_id)
    if not body.rights_acknowledged and not r.settings.get("rights_acknowledged"):
        raise ValidationFailed("Rights acknowledgement is required")
    vals = (
        ([("path", body.path)] if body.path else [])
        + ([("url", body.url)] if body.url else [])
        + ([("url", u.strip()) for u in (body.urls or "").splitlines() if u.strip()])
    )
    if not vals:
        raise ValidationFailed("Provide path or URL")
    out: list[Any] = []
    with ctx.db.transaction() as tx:
        if body.rights_acknowledged:
            tx.conn.execute(
                "UPDATE recap_projects SET settings_json=json_set(settings_json,'$.rights_acknowledged',json('true')) WHERE id=?",
                (recap_id,),
            )
        for kind, value in vals:
            if kind == "url":
                try:
                    out.append(
                        import_video_url(project, recap_id, value, get_source_services(ctx), tx)
                    )
                except (SourceReferenceInvalid, ValueError):
                    out.append({"status": "failed", "error_code": "invalid_url"})
            else:
                try:
                    out.append(import_local_video(project, recap_id, value, tx))
                except PathOutsideProject:
                    out.append({"status": "failed", "error_code": "path_outside_project"})
                except (FrameFlowError, OSError, ValueError, subprocess.SubprocessError):
                    out.append({"status": "failed", "error_code": "import_failed"})
        if all(
            isinstance(result, dict) and result["error_code"] == "invalid_url" for result in out
        ):
            raise HTTPException(status_code=422, detail="No valid import inputs")
    return out


@router.delete("/projects/{project_id}/recap/{recap_id}", status_code=204)
def delete_recap(project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str) -> None:
    if project_id != project.id:
        raise NotFound("Project not found")
    delete_recap_from_context(ctx, project.id, recap_id)


@router.delete("/projects/{project_id}/recap/{recap_id}/items/{item_id}", status_code=204)
def delete_item(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str
) -> None:
    if project_id != project.id:
        raise NotFound("Project not found")
    delete_recap_item_from_context(ctx, project.id, recap_id, item_id)


@router.post(
    "/projects/{project_id}/recap/{recap_id}/items/{item_id}/understand",
    status_code=202,
    response_model=RecapJobResponse,
)
def understand(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str
) -> RecapJobResponse:
    from frameflow.domain.hashing import sha256_json
    from frameflow.services.recap.jobs import enqueue_recap_stage
    from frameflow.services.recap.understanding import source_row

    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    with ctx.db.transaction() as tx:
        source = source_row(tx.conn, project.id, recap_id, item_id)
        return job_response(
            enqueue_recap_stage(
                tx,
                project.id,
                recap_id,
                item_id,
                "understand",
                sha256_json({"sha256": source["sha256"], "language": source["source_language"]}),
            )
        )


@router.get(
    "/projects/{project_id}/recap/{recap_id}/items/{item_id}/transcript",
    response_model=list[RecapTranscriptCue],
)
def transcript(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str
) -> list[RecapTranscriptCue]:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    from frameflow.db.repositories.recap import get_understanding

    u = get_understanding(ctx.db.connection(), project.id, recap_id, item_id)
    if u is None:
        raise NotFound("Understanding not found")
    import json
    from pathlib import Path

    from frameflow.security.paths import resolve_project_path

    artifact = (
        ctx.db.connection()
        .execute(
            """SELECT rel_path FROM recap_artifacts WHERE id=? AND project_id=? AND recap_project_id=?
        AND item_id=? AND kind='transcript' AND status='ready'""",
            (u.transcript_artifact_id, project.id, recap_id, item_id),
        )
        .fetchone()
    )
    if artifact is None:
        raise NotFound("Transcript not found")
    path = resolve_project_path(Path(project.root_path), artifact["rel_path"])
    if not path.is_file():
        raise NotFound("Transcript artifact not found")
    return [
        RecapTranscriptCue.model_validate(cue)
        for cue in json.loads(path.read_text(encoding="utf-8"))["cues"]
    ]


@router.get(
    "/projects/{project_id}/recap/{recap_id}/items/{item_id}/scenes",
    response_model=list[RecapSceneResponse],
    response_model_exclude_unset=True,
)
def scenes(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str
) -> list[dict[str, Any]]:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    from frameflow.db.repositories.recap import get_understanding

    u = get_understanding(ctx.db.connection(), project.id, recap_id, item_id)
    if u is None:
        raise NotFound("Understanding not found")
    return u.scene_map.get("scenes", []) if isinstance(u.scene_map, dict) else []


@router.post(
    "/projects/{project_id}/recap/{recap_id}/items/{item_id}/scripts",
    response_model=RecapScriptResponse,
)
def create_script(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    item_id: str,
    body: dict[str, Any],
) -> RecapScriptResponse:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    if (
        ctx.db.connection()
        .execute("SELECT 1 FROM recap_items WHERE id=? AND recap_project_id=?", (item_id, recap_id))
        .fetchone()
        is None
    ):
        raise NotFound("Recap item not found")
    from frameflow.services.recap.scripts import draft_script

    return script_response(
        draft_script(
            ctx,
            item_id,
            body.get("style", "documentary"),
            body.get("connection_id")
            or _recap(ctx, project, recap_id).settings.get("ai_connection_id"),
        )
    )


@router.post(
    "/projects/{project_id}/recap/{recap_id}/scripts/{script_id}/regenerate",
    response_model=RecapScriptResponse,
)
def regenerate_script_route(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    script_id: str,
    body: dict[str, Any],
) -> RecapScriptResponse:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    if (
        ctx.db.connection()
        .execute(
            "SELECT 1 FROM recap_scripts s JOIN recap_items i ON i.id=s.recap_item_id WHERE s.id=? AND i.recap_project_id=?",
            (script_id, recap_id),
        )
        .fetchone()
        is None
    ):
        raise NotFound("Recap script not found")
    from frameflow.services.recap.scripts import regenerate_script

    return script_response(regenerate_script(ctx, script_id, body.get("instructions", "")))


@router.put(
    "/projects/{project_id}/recap/{recap_id}/scripts/{script_id}",
    response_model=RecapScriptResponse,
)
def edit_script(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    script_id: str,
    body: dict[str, Any],
) -> RecapScriptResponse:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    from frameflow.db.repositories.recap import get_recap_script
    from frameflow.services.recap.scripts import edit_script as save_script

    old = get_recap_script(ctx.db.connection(), script_id)
    if old is None:
        raise NotFound("Recap script not found")
    if (
        ctx.db.connection()
        .execute(
            "SELECT 1 FROM recap_items WHERE id=? AND recap_project_id=?",
            (old.recap_item_id, recap_id),
        )
        .fetchone()
        is None
    ):
        raise NotFound("Recap script not found")
    result = save_script(
        ctx,
        script_id,
        scene_segments=body.get("scene_segments"),
        approve=body.get("approve", False),
        text=body.get("text"),
    )
    return script_response(result)


_RECAP = "/projects/{project_id}/recap/{recap_id}"


@router.post(_ITEM + "/render", status_code=202, response_model=RecapJobResponse)
def render_item(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    item_id: str,
    body: RenderRequest,
) -> RecapJobResponse:
    _require_item(ctx, project_id, project, recap_id, item_id)
    return job_response(queue_clip(ctx, project.id, recap_id, item_id, body.narration_id))


@router.put(_RECAP + "/timeline")
def update_timeline(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    body: TimelineRequest,
) -> RecapTimeline:
    if project_id != project.id:
        raise NotFound("Project not found")
    return save_timeline(ctx, project.id, recap_id, body.item_order, body.expected_version)


@router.get(_RECAP + "/timeline")
def get_timeline(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
) -> RecapTimeline | None:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    return latest_timeline(ctx, recap_id)


@router.post(_RECAP + "/assemble", status_code=202, response_model=RecapJobResponse)
def assemble(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    body: AssembleRequest,
) -> RecapJobResponse:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    return job_response(queue_assembly(ctx, project.id, recap_id, body.timeline_version))


@router.get(_RECAP + "/jobs", response_model=list[RecapJobResponse])
def list_jobs(
    project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str
) -> list[RecapJobResponse]:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    from frameflow.db.rows import select

    jobs = select(
        ctx.db.connection(), "recap_jobs", RecapJob, "recap_project_id=?", (recap_id,), "rowid DESC"
    )
    return [job_response(job) for job in jobs]


@router.get(_RECAP + "/artifacts/{artifact_id}/download", response_class=FileResponse)
def download_recap_artifact(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    recap_id: str,
    artifact_id: str,
) -> FileResponse:
    if project_id != project.id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)
    artifact = decode(
        RecapArtifact,
        ctx.db.connection()
        .execute(
            """SELECT * FROM recap_artifacts WHERE id=? AND project_id=? AND recap_project_id=?
           AND status='ready' AND kind IN ('clip','final','manifest','narration_preview','narration','video')""",
            (artifact_id, project.id, recap_id),
        )
        .fetchone(),
    )
    if artifact is None:
        raise NotFound("Recap artifact not found")
    path = verified_file(Path(project.root_path), artifact)
    return FileResponse(
        path,
        filename=path.name,
        headers={
            "ETag": f'"{artifact.sha256}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
