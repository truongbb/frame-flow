import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.db.repositories.extractions import (
    fail_extraction,
    get_extraction,
    get_extraction_by_job,
    get_pending_extraction,
    insert_extraction,
    list_extractions,
    mark_interrupted_extractions,
    set_extraction_running,
)
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.segments import list_user_edited_segment_ids
from frameflow.domain.extraction import Extraction
from frameflow.domain.types import new_id
from frameflow.errors import NotFound


def ext(app_db, source_id, *, status="queued", job_id=None, **kw):
    with app_db.transaction() as tx:
        e = Extraction(
            id=new_id(),
            source_video_id=source_id,
            mode="asr",
            config_revision=1,
            status=status,
            job_id=job_id,
            created_at=tx.now_iso,
            **kw,
        )
        return insert_extraction(tx, e)


def test_job_input_round_trip_and_upsert(app_db, make_job):
    job = make_job()
    with app_db.transaction() as tx:
        set_job_input(tx, job.id, {"model_id": "m", "n": 1})
    assert get_job_input(app_db.connection(), job.id) == {"model_id": "m", "n": 1}
    with app_db.transaction() as tx:
        set_job_input(tx, job.id, {"snapshot_id": "s"})
    assert get_job_input(app_db.connection(), job.id) == {"snapshot_id": "s"}
    assert get_job_input(app_db.connection(), make_job().id) is None
    with pytest.raises(NotFound), app_db.transaction() as tx:
        set_job_input(tx, new_id(), {})


def test_extraction_job_link_round_trip(app_db, make_source_video, make_job):
    s = make_source_video()
    job = make_job(source_video_id=s.id)
    e = ext(app_db, s.id, job_id=job.id)
    assert get_extraction_by_job(app_db.connection(), job.id).id == e.id
    assert get_extraction(app_db.connection(), e.id).job_id == job.id


def test_list_extractions_newest_first(app_db, make_source_video, frozen_clock):
    s = make_source_video()
    a = ext(app_db, s.id)
    frozen_clock.advance(1)
    b = ext(app_db, s.id)
    assert [x.id for x in list_extractions(app_db.connection(), s.id)] == [b.id, a.id]


def test_set_running_and_mark_interrupted(app_db, make_source_video):
    s = make_source_video()
    running = ext(app_db, s.id)
    done = ext(app_db, s.id, status="no_content")
    with app_db.transaction() as tx:
        r = set_extraction_running(tx, running.id, model_name="m", model_version="1")
        assert (r.status, r.model_name) == ("running", "m")
        assert mark_interrupted_extractions(tx) == [running.id]
    conn = app_db.connection()
    assert (
        get_extraction(conn, running.id).status,
        get_extraction(conn, running.id).error_code,
    ) == (
        "failed",
        "SIDECAR_INTERRUPTED",
    )
    assert get_extraction(conn, done.id).status == "no_content"


def test_fail_extraction_only_if_running(app_db, make_source_video):
    s = make_source_video()
    done = ext(app_db, s.id, status="no_content")
    with app_db.transaction() as tx:
        assert (
            fail_extraction(tx, done.id, error_code="JOB_CANCELLED", only_if_running=True) is None
        )
        assert fail_extraction(tx, done.id, error_code="X").status == "failed"


def _job_waiting(app_db, make_job, source, code):
    from frameflow.domain.enums import JobAttemptState
    from frameflow.jobs.service import transition_job

    job = make_job(source_video_id=source.id, project_id=source.project_id, state="running")
    with app_db.transaction() as tx:
        transition_job(
            tx, job.id, "waiting_review", attempt_state=JobAttemptState.completed, error_code=code
        )
    return job


def test_get_pending_extraction_selects_newest_waiting_review(
    app_db, source_with_active_set, make_job, frozen_clock, make_artifact
):
    src, _ = source_with_active_set
    conn = app_db.connection()
    assert get_pending_extraction(conn, src.id) is None
    art = make_artifact(
        kind="extraction", rel_path=f"x/{new_id()}.json", content=b"{}", source_video_id=src.id
    )
    job1 = _job_waiting(app_db, make_job, src, "EXTRACTION_REPLACEMENT_PENDING")
    frozen_clock.advance(1)
    replacement = ext(app_db, src.id, status="complete", job_id=job1.id, result_artifact_id=art.id)
    assert get_pending_extraction(conn, src.id).id == replacement.id
    frozen_clock.advance(1)
    job2 = _job_waiting(app_db, make_job, src, "EXTRACTION_NO_CONTENT")
    newer = ext(app_db, src.id, status="no_content", job_id=job2.id)
    assert get_pending_extraction(conn, src.id).id == newer.id
    frozen_clock.advance(1)
    job3 = _job_waiting(app_db, make_job, src, "IMAGE_SUBTITLES_UNSUPPORTED")
    ext(app_db, src.id, status="unsupported", job_id=job3.id)
    assert get_pending_extraction(conn, src.id).id == newer.id
    conn.execute("UPDATE jobs SET state='cancelled' WHERE id IN (?,?)", (job1.id, job2.id))
    assert get_pending_extraction(conn, src.id) is None
    # The active extraction itself is never "pending".
    active_job = _job_waiting(app_db, make_job, src, "EXTRACTION_NO_CONTENT")
    conn.execute(
        "UPDATE extractions SET job_id=? WHERE id=?", (active_job.id, src.active_extraction_id)
    )
    assert get_pending_extraction(conn, src.id) is None


def test_list_user_edited_segment_ids(app_db, source_with_active_set):
    src, seg = source_with_active_set
    conn = app_db.connection()
    eid = src.active_extraction_id
    assert list_user_edited_segment_ids(conn, eid) == []
    conn.execute("UPDATE segments SET review_status='needs_review' WHERE id=?", (seg.id,))
    assert list_user_edited_segment_ids(conn, eid) == []
    conn.execute(
        "UPDATE segments SET user_edited_at='2026-12-11T08:00:00.000Z', review_status='untouched' WHERE id=?",
        (seg.id,),
    )
    assert list_user_edited_segment_ids(conn, eid) == [seg.id]
    conn.execute("UPDATE segments SET review_status='needs_review' WHERE id=?", (seg.id,))
    assert list_user_edited_segment_ids(conn, eid) == [seg.id]  # sticky provenance survives
    conn.execute(
        "UPDATE segments SET user_edited_at=NULL, review_status='approved' WHERE id=?", (seg.id,)
    )
    assert list_user_edited_segment_ids(conn, eid) == [seg.id]


def test_historical_v5_migration_uses_explicit_target(tmp_path):
    db = Database(tmp_path / "v5.db")
    assert migrate(db, target=5) == 5
    assert db.connection().execute("PRAGMA user_version").fetchone()[0] == 5
    db.close()


def test_migration_backfills_edit_provenance_from_v4(tmp_path):
    db = Database(tmp_path / "v4.db")
    migrate(db, target=4)
    c = db.connection()
    ts = "2026-12-11T08:00:00.000Z"
    pid, sid, eid = new_id(), new_id(), new_id()
    c.execute("INSERT INTO projects VALUES(?,?,?,?,?,?)", (pid, "p", "/p", ts, ts, 1))
    c.execute(
        "INSERT INTO source_videos(id,project_id,platform,source_ref,source_status,editor_revision,"
        "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
        (sid, pid, "local", "x", "queued", 1, ts, ts),
    )
    c.execute(
        "INSERT INTO extractions(id,source_video_id,mode,config_revision,status,confidence_summary_json,"
        "warnings_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (eid, sid, "asr", 1, "no_content", "{}", "[]", ts),
    )
    for i, status in enumerate(["edited", "untouched"]):
        c.execute(
            "INSERT INTO segments(id,extraction_id,source_video_id,ordinal,start_ms,end_ms,source_text,"
            "translation_status,review_status,content_hash,voice_enabled,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                new_id(),
                eid,
                sid,
                i,
                i * 1000,
                i * 1000 + 500,
                "x",
                "pending",
                status,
                "a" * 64,
                1,
                ts,
            ),
        )
    assert migrate(db) == SCHEMA_VERSION
    rows = c.execute(
        "SELECT review_status, user_edited_at FROM segments ORDER BY ordinal"
    ).fetchall()
    assert [tuple(r) for r in rows] == [("edited", ts), ("untouched", None)]
    db.close()


def test_migration_adds_columns_and_bumps_schema_version(app_db):
    conn = app_db.connection()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert "input_json" in {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert "job_id" in {r[1] for r in conn.execute("PRAGMA table_info(extractions)")}
    assert "user_edited_at" in {r[1] for r in conn.execute("PRAGMA table_info(segments)")}
