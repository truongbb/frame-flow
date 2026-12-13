"""Project-scoped job inspection and control."""

from fastapi import APIRouter

from frameflow.api.context import AppContext
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.jobs import ArtifactView, JobAttemptView, JobView, RetryRequest
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.jobs import get_job_visible_to_project, list_job_attempts
from frameflow.domain.job import Job
from frameflow.domain.types import UUIDStr
from frameflow.errors import NotFound
from frameflow.jobs.batch_status import refresh_source_batch
from frameflow.jobs.policy import classify_error
from frameflow.jobs.service import cancel_job, retry_job
from frameflow.logging.redaction import redact
from frameflow.services.render import get_render_job_input

router = APIRouter(tags=["jobs"])


def _visible(ctx: AppContext, job_id: UUIDStr, project_id: UUIDStr) -> Job:
    job = get_job_visible_to_project(ctx.db.connection(), job_id, project_id)
    if job is None:
        raise NotFound("Job not found")
    return job


def view(ctx: AppContext, job: Job, project_id: UUIDStr) -> JobView:
    conn = ctx.db.connection()
    artifact = (
        get_artifact_for_project(conn, job.output_artifact_id, project_id)
        if job.output_artifact_id
        else None
    )
    inp = get_render_job_input(conn, job.id)
    return JobView.model_validate(
        {
            **job.model_dump(exclude={"input_snapshot_hash", "output_artifact_id"}),
            "error_detail": redact(job.error_detail) if job.error_detail else None,
            "error_class": classify_error(job.error_code) if job.error_code else None,
            "output_artifact": ArtifactView.model_validate(
                {k: getattr(artifact, k) for k in ArtifactView.model_fields}
            )
            if artifact
            else None,
            "snapshot_id": inp.snapshot_id if inp else None,
            "attempt_history": [
                JobAttemptView.model_validate(
                    {
                        k: getattr(a, k)
                        for k in (
                            "id",
                            "attempt_number",
                            "state",
                            "started_at",
                            "finished_at",
                            "error_code",
                        )
                    }
                )
                for a in list_job_attempts(conn, job.id)
            ],
        }
    )


@router.get("/jobs/{job_id}", response_model=JobView, responses=ERROR_RESPONSES)
def job_view(job_id: str, project: ProjectDep, ctx: ContextDep) -> JobView:
    return view(ctx, _visible(ctx, job_id, project.id), project.id)


@router.post("/jobs/{job_id}/cancel", response_model=JobView, responses=ERROR_RESPONSES)
def cancel(job_id: str, project: ProjectDep, ctx: ContextDep) -> JobView:
    with ctx.db.transaction() as tx:
        _visible(ctx, job_id, project.id)
        job = cancel_job(tx, job_id)
        refresh_source_batch(tx, job.source_video_id)
        if ctx.worker is not None:
            worker = ctx.worker
            tx.after_commit(lambda: worker.request_cancel(job_id))
            tx.after_commit(worker.wake)
    return view(ctx, job, project.id)


@router.post("/jobs/{job_id}/retry", response_model=JobView, responses=ERROR_RESPONSES)
def retry(
    job_id: str, project: ProjectDep, ctx: ContextDep, body: RetryRequest | None = None
) -> JobView:
    with ctx.db.transaction() as tx:
        _visible(ctx, job_id, project.id)
        job = retry_job(
            tx,
            job_id,
            acknowledge_possible_charge=body.acknowledge_possible_charge if body else False,
        )
        refresh_source_batch(tx, job.source_video_id)
        if ctx.worker is not None:
            tx.after_commit(ctx.worker.wake)
    return view(ctx, job, project.id)
