import json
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


def _v18_preset(conn: sqlite3.Connection, name: str, voice_json: str) -> str:
    pid = new_id()
    conn.execute(
        "INSERT INTO presets(id,revision,created_at,updated_at,name,extraction_defaults_json,"
        "render_spec_defaults_json,voice_json,translation_profile_json,fitting_json,separation,"
        "auto_run_until) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, 1, T0, T0, name, "{}", "{}", voice_json, "{}", "{}", "off", "preview_rendered"),
    )
    return pid


def _v18_voice_asset(conn: sqlite3.Connection, owner: str | None, **over: object) -> str:
    aid = new_id()
    row = {
        "rel_path": f"presets/{owner}/assets/{aid}.wav",
        "transcript": "Xin chào",
        "created_at": "2026-12-01T01:02:03.000Z",
        **over,
    }
    conn.execute(
        "INSERT INTO preset_assets(id,owner_preset_id,kind,rel_path,sha256,size_bytes,created_at,"
        "transcript) VALUES(?,?,?,?,?,?,?,?)",
        (
            aid,
            owner,
            "voice_reference",
            row["rel_path"],
            "a" * 64,
            123,
            row["created_at"],
            row["transcript"],
        ),
    )
    return aid


def _ref(aid: str) -> str:
    return f'{{"provider":"f5","reference_asset_id":"{aid}"}}'


def _v18(tmp_path):
    db = Database(tmp_path / "v18.db")
    assert migrate(db, target=18) == 18
    return db, db.connection()


def test_0019_moves_referenced_voice_keeping_id(tmp_path):
    db, conn = _v18(tmp_path)
    aid = new_id()
    voice_json = _ref(aid)
    pid = _v18_preset(conn, "Thu-nut-luu", voice_json)
    conn.execute(
        "INSERT INTO preset_assets(id,owner_preset_id,kind,rel_path,sha256,size_bytes,created_at,"
        "transcript) VALUES(?,?,?,?,?,?,?,?)",
        (
            aid,
            pid,
            "voice_reference",
            f"presets/{pid}/assets/{aid}.wav",
            "b" * 64,
            987,
            "2026-12-01T01:02:03.000Z",
            "Lời thoại mẫu",
        ),
    )
    assert migrate(db) == SCHEMA_VERSION >= 20
    row = conn.execute("SELECT * FROM voices").fetchall()
    assert len(row) == 1
    v = row[0]
    assert (v["id"], v["rel_path"], v["sha256"], v["size_bytes"], v["transcript"]) == (
        aid,
        f"presets/{pid}/assets/{aid}.wav",
        "b" * 64,
        987,
        "Lời thoại mẫu",
    )
    assert v["created_at"] == v["updated_at"] == "2026-12-01T01:02:03.000Z"
    assert v["name"] == "Thu-nut-luu"
    assert conn.execute("SELECT COUNT(*) FROM preset_assets WHERE id=?", (aid,)).fetchone()[0] == 0
    assert conn.execute("SELECT voice_json FROM presets WHERE id=?", (pid,)).fetchone()[0] == (
        voice_json
    )
    db.close()


def test_0019_two_presets_one_voice_single_row_min_name(tmp_path):
    db, conn = _v18(tmp_path)
    aid = _v18_voice_asset(conn, None)
    _v18_preset(conn, "Zeta", _ref(aid))
    _v18_preset(conn, "Alpha", _ref(aid))
    migrate(db)
    rows = conn.execute("SELECT id, name FROM voices").fetchall()
    assert [(r["id"], r["name"]) for r in rows] == [(aid, "Alpha")]
    db.close()


def test_0019_blank_sibling_name_does_not_win_over_a_real_one(tmp_path):
    db, conn = _v18(tmp_path)
    aid = _v18_voice_asset(conn, None)
    _v18_preset(conn, "   ", _ref(aid))
    _v18_preset(conn, "Nam", _ref(aid))
    migrate(db)
    rows = conn.execute("SELECT id, name FROM voices").fetchall()
    assert [(r["id"], r["name"]) for r in rows] == [(aid, "Nam")]
    db.close()


def test_0019_long_or_blank_preset_name(tmp_path):
    db, conn = _v18(tmp_path)
    long_id = _v18_voice_asset(conn, None)
    blank_id = _v18_voice_asset(conn, None)
    _v18_preset(conn, "x" * 130, _ref(long_id))
    _v18_preset(conn, "   ", _ref(blank_id))
    migrate(db)
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM voices")}
    assert names[long_id] == "x" * 120
    assert names[blank_id] == "Giọng mẫu"
    db.close()


def test_0019_unreferenced_voice_asset_untouched(tmp_path):
    db, conn = _v18(tmp_path)
    orphan = _v18_voice_asset(conn, None)
    other_pid = _v18_preset(conn, "No voice", "{}")
    superseded = _v18_voice_asset(conn, other_pid)
    migrate(db)
    assert conn.execute("SELECT COUNT(*) FROM voices").fetchone()[0] == 0
    kept = {r[0] for r in conn.execute("SELECT id FROM preset_assets")}
    assert kept == {orphan, superseded}
    db.close()


def test_0019_missing_file_does_not_fail(tmp_path):
    db, conn = _v18(tmp_path)
    aid = _v18_voice_asset(conn, None, rel_path="presets/gone/assets/never-existed.wav")
    _v18_preset(conn, "Ghost", _ref(aid))
    assert migrate(db) == SCHEMA_VERSION
    assert conn.execute("SELECT rel_path FROM voices WHERE id=?", (aid,)).fetchone()[0] == (
        "presets/gone/assets/never-existed.wav"
    )
    db.close()


def test_0019_voices_table_enforces_checks(tmp_path):
    db = Database(tmp_path / "fresh.db")
    migrate(db)
    conn = db.connection()
    insert = "INSERT INTO voices VALUES(?,?,?,?,?,?,?,?)"
    ok = (new_id(), "n", "voices/a.wav", "c" * 64, 1, "t", T0, T0)
    conn.execute(insert, ok)
    for index, bad in ((1, ""), (1, "n" * 121), (5, ""), (5, "t" * 501), (4, -1), (6, "bad")):
        row = list(ok)
        row[0] = new_id()
        row[index] = bad
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, tuple(row))
    db.close()


def test_0020_keeps_rows_and_opens_new_platforms_and_music(tmp_path):
    db = Database(tmp_path / "v19.db")
    assert migrate(db, target=19) == 19
    conn = db.connection()
    conn.execute("INSERT INTO projects VALUES('p1','P','/p1',?,?,1)", (T0, T0))
    source = (
        "INSERT INTO source_videos(id,project_id,platform,source_ref,source_status,"
        "editor_revision,created_at,updated_at) VALUES(?,'p1',?,'x','downloaded',1,?,?)"
    )
    artifact = (
        "INSERT INTO artifacts(id,project_id,source_video_id,kind,path,sha256,size_bytes,"
        "producer_step,producer_config_hash,created_at) VALUES(?,'p1',?,?,?,'h',1,'s','c',?)"
    )
    conn.execute(source, ("s1", "bilibili", T0, T0))
    conn.execute(artifact, ("a1", "s1", "source", "sources/a.mp4", T0))
    conn.commit()
    before = {
        t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in ("source_videos", "artifacts")
    }
    indexes = "SELECT name FROM sqlite_master WHERE type='index' ORDER BY name"
    names = [r[0] for r in conn.execute(indexes)]

    assert migrate(db, target=20) == 20
    for table, rows in before.items():
        assert [dict(r) for r in conn.execute(f"SELECT * FROM {table}")] == [dict(r) for r in rows]
    assert [r[0] for r in conn.execute(indexes)] == names
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    for i, platform in enumerate(("tiktok", "facebook", "youtube")):
        conn.execute(source, (f"n{i}", platform, T0, T0))
    conn.execute(artifact, ("m1", None, "music", "assets/m.m4a", T0))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(source, ("bad", "vimeo", T0, T0))
    db.close()


def test_0021_rewrites_manual_and_ai_review_to_ai_auto(tmp_path):
    db = Database(tmp_path / "v20.db")
    assert migrate(db, target=20) == 20
    conn = db.connection()
    conn.execute("INSERT INTO projects VALUES('p1','P','/p1',?,?,1)", (T0, T0))
    source = (
        "INSERT INTO source_videos(id,project_id,platform,source_ref,source_status,"
        "editor_revision,created_at,updated_at,workflow_mode,workflow_note) "
        "VALUES(?,'p1','bilibili','x','downloaded',1,?,?,?,?)"
    )
    for sid, mode in (("s1", "manual"), ("s2", "ai_review"), ("s3", "ai_auto"), ("s4", None)):
        conn.execute(source, (sid, T0, T0, mode, f"note {sid}"))
    run = (
        "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,"
        "connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,"
        "created_at,updated_at,mode) "
        "VALUES(?,'p1',?,'c',1,'{}',1,'completed','done',1,1,?,?,?)"
    )
    for rid, sid, mode in (
        ("r1", "s1", "manual_tab"),
        ("r2", "s2", "ai_review"),
        ("r3", "s3", "ai_auto"),
    ):
        conn.execute(run, (rid, sid, T0, T0, mode))
    conn.execute(
        "INSERT INTO workflow_settings VALUES(1,?,?)",
        ('{"default_mode":"ai_review","ai_connection_id":"c1","max_turns":12}', T0),
    )
    conn.commit()

    assert migrate(db) == SCHEMA_VERSION
    modes = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, workflow_mode, workflow_note FROM source_videos")}
    assert modes == {
        "s1": ("ai_auto", "note s1"),
        "s2": ("ai_auto", "note s2"),
        "s3": ("ai_auto", "note s3"),
        "s4": (None, "note s4"),
    }
    assert [r[0] for r in conn.execute("SELECT mode FROM ai_runs ORDER BY id")] == ["ai_auto"] * 3
    stored = conn.execute("SELECT value_json FROM workflow_settings").fetchone()[0]
    assert json.loads(stored) == {"ai_connection_id": "c1", "max_turns": 12}

    from frameflow.db.repositories.workflow import get_workflow_settings

    settings = get_workflow_settings(conn)
    assert (settings.ai_connection_id, settings.max_turns) == ("c1", 12)
    db.close()


def test_workflow_settings_written_before_0021_still_load(tmp_path):
    db = Database(tmp_path / "v21.db")
    migrate(db)
    conn = db.connection()
    conn.execute(
        "INSERT INTO workflow_settings VALUES(1,?,?)", ('{"default_mode":"manual","max_turns":9}', T0)
    )
    from frameflow.db.repositories.workflow import get_workflow_settings

    assert get_workflow_settings(conn).max_turns == 9
    db.close()


def test_0023_creates_all_recap_objects(tmp_path):
    db = Database(tmp_path / "v21.db")
    assert migrate(db) == SCHEMA_VERSION
    conn = db.connection()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "recap_projects",
        "recap_items",
        "recap_understanding",
        "recap_scripts",
        "recap_narrations",
        "recap_renders",
        "recap_timelines",
        "recap_artifacts",
        "recap_jobs",
        "recap_job_attempts",
    } <= tables
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {
        "recap_projects_project_name",
        "recap_items_project_ordinal",
        "recap_jobs_queue",
    } <= indexes
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert "recap_script_version_immutable" in triggers



def test_0023_creates_recap_objects(tmp_path):
    db = Database(tmp_path / "v22.db")
    assert migrate(db, target=22) == 22
    assert migrate(db, target=23) == 23
    tables = {r[0] for r in db.connection().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"recap_projects", "recap_items", "recap_jobs", "recap_artifacts"} <= tables
    db.close()


def test_preview_recap_v21_upgrades_without_losing_data(tmp_path):
    from frameflow.db.migrate import _sql

    db = Database(tmp_path / "preview.db")
    migrate(db, target=20)
    conn = db.connection()
    conn.executescript(_sql(23))
    conn.execute("PRAGMA user_version=21")
    conn.execute("INSERT INTO projects VALUES('p','Preview','/preview',?,?,1)", (T0, T0))
    conn.execute("INSERT INTO recap_projects VALUES('r','p','Recap','vi','draft','{}',1,?,?)", (T0, T0))
    conn.execute("INSERT INTO workflow_settings VALUES(1,?,?)", ('{"default_mode":"manual","max_turns":9}', T0))
    assert migrate(db) == SCHEMA_VERSION
    assert conn.execute("SELECT name FROM recap_projects WHERE id='r'").fetchone()[0] == "Recap"
    assert "default_mode" not in json.loads(conn.execute("SELECT value_json FROM workflow_settings").fetchone()[0])
    assert "region_id" in {row[1] for row in conn.execute("PRAGMA table_info(segments)")}
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert migrate(db) == SCHEMA_VERSION
    db.close()


def test_0025_turns_every_existing_connection_on(tmp_path):
    db = Database(tmp_path / "v24.db")
    assert migrate(db, target=24) == 24
    conn = db.connection()
    conn.execute(
        "INSERT INTO ai_connections (id,label,provider,protocol,base_url,model,timeout_s,"
        "revision,updated_at) VALUES ('c','Gemini','gemini','gemini_native',"
        "'https://example.com/v1beta','gemini-test',20,3,'2026-12-11T08:00:00.000Z')"
    )
    assert migrate(db) == SCHEMA_VERSION
    assert tuple(conn.execute("SELECT enabled, revision FROM ai_connections").fetchone()) == (1, 3)
    # The previous database is kept before the upgrade, as for every migration.
    assert list((tmp_path / "backups").glob(f"v24.db.before-v{SCHEMA_VERSION}-*.sqlite3"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE ai_connections SET enabled=2")
    db.close()
