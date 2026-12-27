from fastapi import APIRouter
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.services.recap.jobs import cancel_recap_job,retry_recap_job,resume_recap_item
router=APIRouter(tags=['recap'])
@router.post('/projects/{project_id}/recap/{recap_id}/jobs/{job_id}/cancel')
def cancel(project_id:str,recap_id:str,job_id:str,project:ProjectDep,ctx:ContextDep): return {'status':cancel_recap_job(ctx,recap_id,job_id) or 'cancelled'}
@router.post('/projects/{project_id}/recap/{recap_id}/jobs/{job_id}/retry')
def retry(project_id:str,recap_id:str,job_id:str,project:ProjectDep,ctx:ContextDep): return {'status':retry_recap_job(ctx,recap_id,job_id) or 'queued'}
@router.post('/projects/{project_id}/recap/items/{item_id}/resume')
def resume(project_id:str,item_id:str,project:ProjectDep,ctx:ContextDep): return {'status':resume_recap_item(ctx,item_id) or 'queued'}
