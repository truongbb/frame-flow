import sqlite3

import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.domain.types import new_id
from frameflow.errors import SchemaTooNew


def test_upgrade_preserves_v1_rows_and_idempotent(tmp_path):
    db = Database(tmp_path / "v1.db")
    assert migrate(db, target=1) == 1
    pid = new_id()
    db.connection().execute(
        "INSERT INTO projects VALUES(?,?,?,?,?,?)",
        (
            pid,
            "historical",
            "/synthetic",
            "2026-12-11T08:00:00.000Z",
            "2026-12-11T08:00:00.000Z",
            1,
        ),
    )
    assert migrate(db) == SCHEMA_VERSION and migrate(db) == SCHEMA_VERSION
    assert (
        db.connection().execute("SELECT name FROM projects WHERE id=?", (pid,)).fetchone()[0]
        == "historical"
    )
    db.close()


def test_newer_schema_refused(tmp_path):
    db = Database(tmp_path / "new.db")
    db.connection().execute("PRAGMA user_version=99")
    with pytest.raises(SchemaTooNew):
        migrate(db)
    db.close()


def test_failed_step_rolls_back(tmp_path, monkeypatch):
    from frameflow.db import migrate as module

    db = Database(tmp_path / "bad.db")
    real = module.MIGRATIONS[0]
    bad = tmp_path / "bad.sql"
    bad.write_text("CREATE TABLE partial(a TEXT);\nTHIS IS BROKEN;")
    monkeypatch.setattr(module, "MIGRATIONS", [real, bad])
    with pytest.raises(sqlite3.OperationalError):
        migrate(db, target=2)
    assert db.connection().execute("PRAGMA user_version").fetchone()[0] == 1
    assert (
        db.connection().execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone()
        is None
    )
    db.close()


T0 = "2026-12-11T08:00:00.000Z"


def _populate_v6(conn: sqlite3.Connection) -> dict[str, str]:
    ids = {k: new_id() for k in ("project", "preset", "asset", "batch", "source", "art", "wm")}
    conn.execute(
        "INSERT INTO projects VALUES(?,?,?,?,?,?)", (ids["project"], "p", "/synthetic", T0, T0, 1)
    )
    conn.execute(
        "INSERT INTO presets(id,revision,created_at,updated_at,name,extraction_defaults_json,"
        "render_spec_defaults_json,voice_json,translation_profile_json,fitting_json,separation,"
        "auto_run_until) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (ids["preset"], 1, T0, T0, "x", "{}", "{}", "{}", "{}", "{}", "off", "preview_rendered"),
    )
    conn.execute(
        "INSERT INTO preset_assets VALUES(?,?,?,?,?,?,?)",
        (ids["asset"], ids["preset"], "watermark", "presets/a.png", "0" * 64, 3, T0),
    )
    conn.execute(
        "INSERT INTO batches(id,project_id,preset_id,preset_revision,applied_preset_json,"
        "input_count,completed_count,failed_count,revision,created_at,status) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (ids["batch"], ids["project"], ids["preset"], 1, '{"name":"x"}', 1, 0, 0, 1, T0, "created"),
    )
    conn.execute(
        "INSERT INTO source_videos(id,batch_id,project_id,platform,source_ref,source_status,"
        "editor_revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (ids["source"], ids["batch"], ids["project"], "local", "/x.mp4", "downloaded", 1, T0, T0),
    )
    for aid, kind, path in (
        (ids["art"], "voice_track", "v.wav"),
        (ids["wm"], "watermark", "w.png"),
    ):
        conn.execute(
            "INSERT INTO artifacts(id,project_id,source_video_id,kind,path,sha256,size_bytes,"
            "producer_step,producer_config_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (aid, ids["project"], ids["source"], kind, path, "1" * 64, 5, "s", "h", T0),
        )
    conn.execute(
        "INSERT INTO source_voice_tracks VALUES(?,?,?,?)", (ids["source"], ids["art"], 0, T0)
    )
    conn.execute(
        "INSERT INTO translation_cache VALUES(?,?,?,?,?,?)",
        ("r" * 64, new_id(), "xin chao", None, ids["art"], T0),
    )
    return ids


def test_v7_rebuild_keeps_populated_v6_rows_and_foreign_keys(tmp_path):
    db = Database(tmp_path / "v6.db")
    assert migrate(db, target=6) == 6
    conn = db.connection()
    ids = _populate_v6(conn)
    assert migrate(db, target=7) == 7
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    asset = conn.execute("SELECT kind, transcript FROM preset_assets").fetchone()
    assert tuple(asset) == ("watermark", None)
    kinds = sorted(r[0] for r in conn.execute("SELECT kind FROM artifacts"))
    assert kinds == ["voice_track", "watermark"]
    assert conn.execute("SELECT artifact_id FROM source_voice_tracks").fetchone()[0] == ids["art"]
    assert (
        conn.execute("SELECT name FROM sqlite_master WHERE name='artifacts_producer'").fetchone()
        is not None
    )
    # The new kind is accepted; the transcript rule is enforced both ways.
    conn.execute(
        "INSERT INTO artifacts(id,project_id,kind,path,sha256,size_bytes,producer_step,"
        "producer_config_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (new_id(), ids["project"], "voice_reference", "assets/r.wav", "2" * 64, 9, "f", "h", T0),
    )
    insert = "INSERT INTO preset_assets VALUES(?,?,?,?,?,?,?,?)"
    conn.execute(
        insert, (new_id(), ids["preset"], "voice_reference", "r.wav", "3" * 64, 1, T0, "Xin")
    )
    for kind, transcript in (("voice_reference", None), ("voice_reference", ""), ("font", "x")):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, (new_id(), None, kind, "f", "4" * 64, 1, T0, transcript))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, (new_id(), None, "voice_reference", "f", "4" * 64, 1, T0, "x" * 501))
    # Deleting the owning preset still nulls the owner (FK action survived the rebuild).
    conn.execute("UPDATE source_videos SET batch_id=NULL")
    conn.execute("DELETE FROM batches")
    conn.execute("DELETE FROM presets")
    owners = {r[0] for r in conn.execute("SELECT owner_preset_id FROM preset_assets")}
    assert owners == {None}
    db.close()


def test_v11_rebuild_keeps_jobs_and_accepts_runtime_install(tmp_path):
    db = Database(tmp_path / "v10.db")
    assert migrate(db, target=10) == 10
    conn = db.connection()
    job_id, attempt_id = new_id(), new_id()
    cols = (
        "id,project_id,source_video_id,kind,state,step,revision,attempts,max_attempts,"
        "input_snapshot_hash,created_at,updated_at,input_json"
    )
    conn.execute(
        f"INSERT INTO jobs({cols}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (job_id, None, None, "model_install", "completed", "done", 2, 1, 3, "1" * 64, T0, T0, '{"model_id":"m"}'),
    )
    conn.execute(
        "INSERT INTO job_attempts(id,job_id,attempt_number,input_snapshot_hash,work_path,state,started_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (attempt_id, job_id, 1, "1" * 64, "jobs/a", "completed", T0),
    )
    assert migrate(db, target=11) == 11
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    row = conn.execute(f"SELECT {cols} FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert tuple(row) == (job_id, None, None, "model_install", "completed", "done", 2, 1, 3, "1" * 64, T0, T0, '{"model_id":"m"}')
    assert conn.execute("SELECT job_id FROM job_attempts").fetchone()[0] == job_id
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='jobs'")}
    assert {"jobs_queue", "jobs_source"} <= indexes
    conn.execute(
        f"INSERT INTO jobs({cols}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (new_id(), None, None, "runtime_install", "queued", "queued", 1, 0, 3, "2" * 64, T0, T0, None),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            f"INSERT INTO jobs({cols}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id(), None, None, "bogus", "queued", "queued", 1, 0, 3, "3" * 64, T0, T0, None),
        )
    with pytest.raises(sqlite3.IntegrityError):  # project-less is still limited to the listed kinds
        conn.execute(
            f"INSERT INTO jobs({cols}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id(), None, None, "render", "queued", "queued", 1, 0, 3, "4" * 64, T0, T0, None),
        )
    db.close()


def test_runtime_install_job_is_project_and_source_less():
    from frameflow.domain.job import Job

    job = Job(
        id=new_id(), project_id=None, source_video_id=None, kind="runtime_install",
        input_snapshot_hash="5" * 64, created_at=T0, updated_at=T0,
    )
    assert job.kind == "runtime_install"
