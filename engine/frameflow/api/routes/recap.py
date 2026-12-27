from __future__ import annotations
from pathlib import Path
from urllib.parse import urlparse
from typing import Annotated
from fastapi import APIRouter, Body, HTTPException, UploadFile, File
from pydantic import Field
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.db.repositories.recap import create_recap_project, get_recap_project_for_project, list_recap_items, insert_recap_item, insert_recap_job
from frameflow.domain.recap import RecapProject, RecapItem, RecapJob
from frameflow.domain.types import new_id
from frameflow.domain.time import format_utc
from frameflow.errors import NotFound, ValidationFailed
from frameflow.services.recap.ingest import import_local_video
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.media.sources.base import SourceInput, parse_source_input
from frameflow.errors import SourceReferenceInvalid
from frameflow.api.schemas.common import ApiModel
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
 r=_recap(ctx,project,recap_id)
 if not body.rights_acknowledged and not r.settings.get('rights_acknowledged'): raise ValidationFailed('Rights acknowledgement is required')
 vals=([('path',body.path)] if body.path else [])+([('url',body.url)] if body.url else [])+([('url',u.strip()) for u in (body.urls or '').splitlines() if u.strip()])
 if not vals: raise ValidationFailed('Provide path or URL')
 out=[]
 valid_url_count = 0
 for kind, value in vals:
  if kind == "url":
   try:
    parse_source_input(SourceInput(kind="url", value=value))
    valid_url_count += 1
   except SourceReferenceInvalid:
    pass
  else:
   valid_url_count += 1
 if valid_url_count == 0:
  raise HTTPException(status_code=422, detail="No valid import inputs")
 with ctx.db.transaction() as tx:
  if body.rights_acknowledged: tx.conn.execute("UPDATE recap_projects SET settings_json=json_set(settings_json,'$.rights_acknowledged',1) WHERE id=?",(recap_id,))
  for kind,value in vals:
   if kind=='url':
    p=urlparse(value)
    if p.scheme not in ('http','https') or not p.netloc: out.append({'url':value,'status':'failed','error_code':'invalid_url'}); continue
    iid=new_id(); ordinal=tx.conn.execute('SELECT COALESCE(MAX(ordinal),-1)+1 FROM recap_items WHERE recap_project_id=?',(recap_id,)).fetchone()[0]
    item=insert_recap_item(tx,project.id,RecapItem(id=iid,recap_project_id=recap_id,ordinal=ordinal,source_kind='url',source_url=value))
    insert_recap_job(tx,RecapJob(id=new_id(),project_id=project.id,recap_project_id=recap_id,item_id=iid,stage='import',input_revision=item.revision,created_at=format_utc(ctx.clock.now())))
    out.append(item)
   else:
    src=Path(value).expanduser().resolve(); root=Path(project.root_path).resolve()
    if not src.is_relative_to(root): out.append({'path':value,'status':'failed','error_code':'path_outside_project'}); continue
    try: out.append(import_local_video(project,recap_id,str(src),tx, resolve_ffmpeg_tools(ctx.settings)))
    except Exception as exc: out.append({'path':value,'status':'failed','error_code':'import_failed','error_message':str(exc)})
 return out

@router.delete('/projects/{project_id}/recap/{recap_id}', status_code=204)
def delete_recap(project_id:str, project:ProjectDep, ctx:ContextDep, recap_id:str):
    if project_id != project.id: raise NotFound('Project not found')
    _recap(ctx, project, recap_id)
    with ctx.db.transaction() as tx:
        tx.conn.execute('DELETE FROM recap_projects WHERE project_id=? AND id=?',(project.id,recap_id))

@router.delete('/projects/{project_id}/recap/{recap_id}/items/{item_id}', status_code=204)
def delete_item(project_id:str, project:ProjectDep, ctx:ContextDep, recap_id:str, item_id:str):
    if project_id != project.id: raise NotFound('Project not found')
    _recap(ctx, project, recap_id)
    with ctx.db.transaction() as tx:
        row=tx.conn.execute('DELETE FROM recap_items WHERE id=? AND recap_project_id=? RETURNING id',(item_id,recap_id)).fetchone()
        if row is None: raise NotFound('Recap item not found')
