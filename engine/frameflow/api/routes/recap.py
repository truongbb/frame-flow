from __future__ import annotations

import subprocess

from fastapi import APIRouter, HTTPException

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.schemas.common import ApiModel
from frameflow.db.repositories.recap import (
 create_recap_project,
 get_recap_project_for_project,
 list_recap_items,
)
from frameflow.domain.recap import RecapProject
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
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.services.recap.ingest import import_local_video, import_video_url

router=APIRouter(tags=['recap'])
class CreateRecap(ApiModel):
 name: str = 'AI Recap'
 language: str = 'vi'
 rights_acknowledged: bool = False
class ImportRequest(ApiModel):
 path: str | None = None
 url: str | None = None
 urls: str | None = None
 rights_acknowledged: bool = False

def _recap(ctx, project, rid):
 r=get_recap_project_for_project(ctx.db.connection(),project.id,rid)
 if r is None: raise NotFound('Recap project not found')
 return r
@router.post('/projects/{project_id}/recap',response_model=RecapProject,status_code=201)
def create(project_id:str, project:ProjectDep, ctx:ContextDep, body:CreateRecap):
 if project_id!=project.id: raise NotFound('Project not found')
 now=format_utc(ctx.clock.now()); r=RecapProject(id=new_id(),project_id=project.id,name=body.name,language=body.language,settings={'rights_acknowledged':body.rights_acknowledged},created_at=now,updated_at=now)
 with ctx.db.transaction() as tx: return create_recap_project(tx,r)
@router.get('/projects/{project_id}/recap/{recap_id}',response_model=RecapProject)
def get(project_id:str,project:ProjectDep,ctx:ContextDep,recap_id:str):
 if project_id!=project.id: raise NotFound('Project not found')
 return _recap(ctx,project,recap_id)
@router.get('/projects/{project_id}/recap/{recap_id}/items')
def items(project_id:str,project:ProjectDep,ctx:ContextDep,recap_id:str):
 if project_id!=project.id: raise NotFound('Project not found')
 _recap(ctx,project,recap_id); return list_recap_items(ctx.db.connection(),project.id,recap_id)
@router.post('/projects/{project_id}/recap/{recap_id}/items/import')
def import_items(project_id:str, project:ProjectDep, ctx:ContextDep, recap_id:str, body:ImportRequest):
 if project_id!=project.id: raise NotFound('Project not found')
 from frameflow.services.recap.jobs import require_enabled
 require_enabled(ctx)
 r=_recap(ctx,project,recap_id)
 if not body.rights_acknowledged and not r.settings.get('rights_acknowledged'): raise ValidationFailed('Rights acknowledgement is required')
 vals=([('path',body.path)] if body.path else [])+([('url',body.url)] if body.url else [])+([('url',u.strip()) for u in (body.urls or '').splitlines() if u.strip()])
 if not vals: raise ValidationFailed('Provide path or URL')
 out=[]
 with ctx.db.transaction() as tx:
  if body.rights_acknowledged:
   tx.conn.execute("UPDATE recap_projects SET settings_json=json_set(settings_json,'$.rights_acknowledged',json('true')) WHERE id=?",(recap_id,))
  for kind,value in vals:
   if kind=="url":
    try:
     out.append(import_video_url(project,recap_id,value,get_source_services(ctx),tx))
    except (SourceReferenceInvalid,ValueError):
     out.append({"status":"failed","error_code":"invalid_url"})
   else:
    try:
     out.append(import_local_video(project,recap_id,value,tx))
    except PathOutsideProject:
     out.append({"status":"failed","error_code":"path_outside_project"})
    except (FrameFlowError,OSError,ValueError,subprocess.SubprocessError):
     out.append({"status":"failed","error_code":"import_failed"})
  if all(isinstance(result,dict) and result["error_code"]=="invalid_url" for result in out):
   raise HTTPException(status_code=422,detail="No valid import inputs")
 return out

def _remove_children(tx, recap_id, item_id=None):
    args=(recap_id,item_id,item_id)
    scope="recap_project_id=? AND (? IS NULL OR item_id=?)"
    tx.conn.execute(f"DELETE FROM recap_job_attempts WHERE job_id IN (SELECT id FROM recap_jobs WHERE {scope})",args)
    for table in ("recap_jobs","recap_artifacts"):
        tx.conn.execute(f"DELETE FROM {table} WHERE {scope}",args)
    for table in ("recap_renders","recap_narrations","recap_scripts","recap_understanding"):
        tx.conn.execute(f"DELETE FROM {table} WHERE recap_item_id IN (SELECT id FROM recap_items WHERE recap_project_id=? AND (? IS NULL OR id=?))",args)
    if item_id:
        tx.conn.execute("UPDATE recap_projects SET settings_json=json_remove(settings_json,?),revision=revision+1 WHERE id=?",(f"$.import_inputs.{item_id}",recap_id))
    else:
        tx.conn.execute("DELETE FROM recap_timelines WHERE recap_project_id=?",(recap_id,))
        tx.conn.execute("DELETE FROM recap_items WHERE recap_project_id=?",(recap_id,))

@router.delete('/projects/{project_id}/recap/{recap_id}', status_code=204)
def delete_recap(project_id:str, project:ProjectDep, ctx:ContextDep, recap_id:str):
    if project_id != project.id: raise NotFound('Project not found')
    _recap(ctx, project, recap_id)
    with ctx.db.transaction() as tx:
        _remove_children(tx,recap_id)
        tx.conn.execute('DELETE FROM recap_projects WHERE project_id=? AND id=?',(project.id,recap_id))

@router.delete('/projects/{project_id}/recap/{recap_id}/items/{item_id}', status_code=204)
def delete_item(project_id:str, project:ProjectDep, ctx:ContextDep, recap_id:str, item_id:str):
    if project_id != project.id: raise NotFound('Project not found')
    _recap(ctx, project, recap_id)
    with ctx.db.transaction() as tx:
        _remove_children(tx,recap_id,item_id)
        row=tx.conn.execute('DELETE FROM recap_items WHERE id=? AND recap_project_id=? RETURNING id',(item_id,recap_id)).fetchone()
        if row is None: raise NotFound('Recap item not found')

@router.post('/projects/{project_id}/recap/{recap_id}/items/{item_id}/understand')
def understand(project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str):
    if project_id != project.id: raise NotFound('Project not found')
    r = _recap(ctx, project, recap_id)
    from frameflow.db.repositories.recap import get_understanding, insert_understanding, update_recap_item_status
    from frameflow.services.recap.understanding import understand_item
    item = ctx.db.connection().execute('SELECT * FROM recap_items WHERE id=? AND recap_project_id=?',(item_id,recap_id)).fetchone()
    if item is None: raise NotFound('Recap item not found')
    result = understand_item(ctx, item_id)
    from frameflow.domain.recap import RecapUnderstanding
    from frameflow.domain.enums import RecapItemStatus
    model = RecapUnderstanding(recap_item_id=item_id, scene_map=result.to_dict(), model_id=result.model_id, config_hash=result.config_hash)
    with ctx.db.transaction() as tx:
        tx.conn.execute('DELETE FROM recap_understanding WHERE recap_item_id=?',(item_id,))
        insert_understanding(tx, project.id, recap_id, model)
        if result.status == 'needs_review':
            update_recap_item_status(tx, project.id, recap_id, item_id, RecapItemStatus.needs_review, error_code='understanding_low_confidence', error_message='Transcript or scene confidence requires review')
        else:
            update_recap_item_status(tx, project.id, recap_id, item_id, RecapItemStatus.ready)
    return result.to_dict()

@router.get('/projects/{project_id}/recap/{recap_id}/items/{item_id}/transcript')
def transcript(project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str):
    if project_id != project.id: raise NotFound('Project not found')
    _recap(ctx, project, recap_id)
    from frameflow.db.repositories.recap import get_understanding
    u = get_understanding(ctx.db.connection(), project.id, recap_id, item_id)
    if u is None: raise NotFound('Understanding not found')
    return u.scene_map.get('transcript', []) if isinstance(u.scene_map, dict) else []

@router.get('/projects/{project_id}/recap/{recap_id}/items/{item_id}/scenes')
def scenes(project_id: str, project: ProjectDep, ctx: ContextDep, recap_id: str, item_id: str):
    if project_id != project.id: raise NotFound('Project not found')
    _recap(ctx, project, recap_id)
    from frameflow.db.repositories.recap import get_understanding
    u = get_understanding(ctx.db.connection(), project.id, recap_id, item_id)
    if u is None: raise NotFound('Understanding not found')
    return u.scene_map.get('scenes', []) if isinstance(u.scene_map, dict) else []
