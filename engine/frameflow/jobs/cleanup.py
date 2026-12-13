from dataclasses import dataclass
from datetime import datetime, timedelta, UTC
from pathlib import Path
import shutil
from frameflow.db.connection import Transaction
from frameflow.db.repositories.artifacts import list_artifacts, mark_artifacts_stale
from frameflow.db.repositories.snapshots import list_render_snapshots
from frameflow.db.repositories.jobs import list_jobs, list_job_attempts
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, JobState
from frameflow.jobs.handlers import HandlerOutcome
from frameflow.security.paths import resolve_project_path
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.domain.hashing import sha256_json
from frameflow.domain.enums import JobKind

CLEANUP_RETENTION_DAYS=7
@dataclass(frozen=True)
class CleanupPlan:
    artifact_ids:list[str]
    files:list[str]

def pinned_artifact_ids(conn, project_id:str)->set[str]:
    pinned=set()
    for row in conn.execute("SELECT body_json FROM render_snapshots WHERE project_id=?",(project_id,)):
        import json
        try:
            body=json.loads(row[0])
            for key in ("source_artifact","extraction_id","voice_track","assets","voice_artifacts","separation"):
                val=body.get(key)
                if isinstance(val,dict):
                    for x in val.values():
                        if isinstance(x,dict) and isinstance(x.get("artifact_id"),str): pinned.add(x["artifact_id"])
                elif isinstance(val,str): pinned.add(val)
            for seg in body.get("segments",[]):
                if isinstance(seg,dict) and isinstance(seg.get("voice_artifact_id"),str): pinned.add(seg["voice_artifact_id"])
        except Exception: pass
    return pinned

def plan_cleanup(tx:Transaction, project, *, now:datetime)->CleanupPlan:
    cutoff=(now - timedelta(days=CLEANUP_RETENTION_DAYS)).isoformat().replace("+00:00","Z")
    pinned=pinned_artifact_ids(tx.conn, project.id)
    deletable=[a for a in list_artifacts(tx.conn, project.id) if a.id not in pinned and a.status==ArtifactStatus.ready and a.created_at < cutoff and (a.kind==ArtifactKind.voice_track or (a.kind==ArtifactKind.render and a.producer_step=="preview_render"))]
    mark_artifacts_stale(tx,[a.id for a in deletable])
    return CleanupPlan([a.id for a in deletable],[a.path for a in deletable])

def cleanup_handler(ctx):
    from frameflow.db.repositories.projects import get_project
    project=get_project(ctx.db.connection(), ctx.job.project_id or "")
    if project is None: return HandlerOutcome("failed", error_code="NOT_FOUND", error_detail="Project not found")
    with ctx.db.transaction() as tx:
        plan=plan_cleanup(tx, project, now=tx.now)
        tx.after_commit(lambda: _delete(project, plan.files))
    return HandlerOutcome("completed")

def _delete(project, files):
    root=Path(project.root_path)
    for rel in files:
        try:
            p=resolve_project_path(root, rel)
            if p.is_symlink(): p.unlink()
            elif p.is_file(): p.unlink()
        except Exception: pass

def enqueue_cleanup_if_due(tx:Transaction, project_id:str):
    row=tx.conn.execute("SELECT 1 FROM jobs WHERE project_id=? AND kind='cleanup' AND state IN ('queued','running')",(project_id,)).fetchone()
    if row: return None
    recent=tx.conn.execute("SELECT 1 FROM jobs WHERE project_id=? AND kind='cleanup' AND state='completed' AND finished_at >= datetime('now','-1 day')",(project_id,)).fetchone()
    if recent: return None
    j=create_job(tx,kind=JobKind.cleanup,project_id=project_id,source_video_id=None,input_snapshot_hash=sha256_json({"cleanup":project_id}))
    return enqueue_job(tx,j.id)
