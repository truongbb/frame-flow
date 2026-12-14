from __future__ import annotations

from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.artifacts import get_artifact
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.domain.enums import AutoRunUntil
from frameflow.domain.hashing import sha256_json
from frameflow.errors import NotFound, RevisionConflict, DependenciesStale
from frameflow.jobs.chains import build_chain, chain_kinds_for_source
from frameflow.media.extraction.service import prepare_extract_input, require_downloaded

def _check(source, config, request):
    if source.editor_revision != request.expected_editor_revision or (config.revision if config else None) != request.expected_extraction_config_revision:
        raise RevisionConflict(current_revision=source.editor_revision, details={"extraction_config_revision": config.revision if config else None})
    require_downloaded(source)
    errors = {}
    if source.localization_settings is None:
        errors["localization_settings"] = ["Save localization settings before starting"]
    if config is None:
        errors["extraction_config"] = ["Save extraction settings before starting"]
    elif config.mode in ("ocr", "hybrid") and config.region is None:
        errors["extraction_region"] = ["OCR needs a subtitle region"]
    if errors:
        raise DependenciesStale("Source setup is incomplete", field_errors=errors)

def start_source(db, *, project_id: str, source_id: str, request, registry, after_commit=None):
    conn = db.connection()
    source = get_source_video_for_project(conn, source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    config = get_extraction_config(conn, source.id)
    _check(source, config, request)
    # Active starts return before file/model checks, so repeated clicks remain idempotent.
    with db.transaction() as tx:
        current = get_source_video_for_project(tx.conn, source.id, project_id)
        if current is None:
            raise NotFound("Source not found")
        _check(current, get_extraction_config(tx.conn, source.id), request)
        active = [j.id for j in list_jobs(tx.conn, source_video_id=source.id) if j.state in ("created", "queued", "running", "waiting_review")]
        if active:
            return {"started": False, "job_ids": active}
    prepared = prepare_extract_input(conn, source, config, registry)
    with db.transaction() as tx:
        source = get_source_video_for_project(tx.conn, source_id, project_id)
        if source is None:
            raise NotFound("Source not found")
        _check(source, get_extraction_config(tx.conn, source.id), request)
        active = [j.id for j in list_jobs(tx.conn, source_video_id=source.id) if j.state in ("created", "queued", "running", "waiting_review")]
        if active:
            return {"started": False, "job_ids": active}
        spec = get_render_spec(tx.conn, source.id)
        ids = source.separation_artifact_ids
        separation_ready = bool(ids and all((a := get_artifact(tx.conn, i)) is not None and a.status == "ready" for i in [ids.background_artifact_id, *([ids.vocals_artifact_id] if ids.vocals_artifact_id else [])]))
        kinds = chain_kinds_for_source(source, until=AutoRunUntil(request.until), render_spec=spec.value if spec else None, separation_ready=separation_ready)
        jobs = build_chain(tx, source, kinds, None, prepared_extract=prepared)
        if jobs:
            value = get_job_input(tx.conn, jobs[0].id) or {}
            value["source_start_chain_key"] = sha256_json({"chain": "source-start", "source_id": source.id, "extraction_config_revision": config.revision, "editor_revision": source.editor_revision, "until": request.until})
            set_job_input(tx, jobs[0].id, value)
        if after_commit:
            tx.after_commit(after_commit)
        return {"started": True, "job_ids": [j.id for j in jobs]}
