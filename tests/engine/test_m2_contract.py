import sqlite3

import pytest
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.db.repositories.artifacts import get_artifact_by_path
from frameflow.db.repositories.extractions import (
    get_extraction_config,
    set_extraction_config_source_hash,
    upsert_extraction_config,
)
from frameflow.db.repositories.sources import (
    find_source_by_ref,
    get_source_video,
    list_sources_for_project,
    mark_sources_status,
    update_source_video,
)
from frameflow.db.repositories.tool_installs import get_tool_install, insert_tool_install
from frameflow.domain.enums import Platform
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.tools import ToolInstall
from frameflow.domain.types import new_id
from frameflow.errors import (
    AssetInvalid,
    ConfigInvalid,
    CredentialInvalid,
    ErrorCode,
    SourceFailureError,
    SourceReferenceInvalid,
    ToolUpdateInProgress,
)
from frameflow.security.keystore import MemoryKeyStore

TOKEN = "t" * 40
H = "b" * 64


def test_migration_0004_adds_source_columns(app_db):
    cols = {r[1] for r in app_db.connection().execute("PRAGMA table_info(source_videos)")}
    assert {"title", "error_code", "duplicate_of_source_id"} <= cols and SCHEMA_VERSION >= 4
    assert app_db.connection().execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migration_from_schema_3_preserves_sources_and_references(tmp_path):
    db = Database(tmp_path / "v3.db")
    assert migrate(db, target=3) == 3
    c = db.connection()
    pid, sid, aid, jid = new_id(), new_id(), new_id(), new_id()
    ts = "2026-12-11T08:00:00.000Z"
    c.execute("INSERT INTO projects VALUES(?,?,?,?,?,?)", (pid, "p", "/p", ts, ts, 1))
    c.execute(
        "INSERT INTO source_videos(id,project_id,platform,source_ref,platform_source_id,"
        "source_status,editor_revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            sid,
            pid,
            "bilibili",
            "https://www.bilibili.com/video/BV1GJ411x7h7",
            "BV1GJ411x7h7",
            "queued",
            1,
            ts,
            ts,
        ),
    )
    c.execute(
        "INSERT INTO artifacts(id,project_id,source_video_id,kind,path,sha256,size_bytes,"
        "producer_step,producer_config_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (aid, pid, sid, "source", "sources/x.mp4", H, 1, "download", H, ts),
    )
    c.execute(
        "INSERT INTO jobs(id,project_id,source_video_id,kind,state,step,revision,attempts,"
        "max_attempts,input_snapshot_hash,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (jid, pid, sid, "download", "created", "created", 1, 0, 3, H, ts, ts),
    )
    assert migrate(db) == SCHEMA_VERSION
    s = get_source_video(c, sid)
    assert s is not None and s.title is None and s.platform_source_id == "BV1GJ411x7h7"
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    # The unique identity index survives the table rebuild.
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(
            "INSERT INTO source_videos(id,project_id,platform,source_ref,platform_source_id,"
            "source_status,editor_revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (new_id(), pid, "bilibili", "x", "BV1GJ411x7h7", "queued", 1, ts, ts),
        )
    db.close()


def test_rednote_platform_accepted(make_source_video):
    s = make_source_video(platform="rednote", source_ref="https://www.xiaohongshu.com/explore/a")
    assert s.platform == Platform.rednote


def test_source_video_round_trips_new_fields(app_db, make_source_video):
    a = make_source_video()
    b = make_source_video()
    with app_db.transaction() as tx:
        update_source_video(
            tx,
            b.id,
            title="标题",
            error_code=ErrorCode.SOURCE_UNAVAILABLE,
            duplicate_of_source_id=a.id,
        )
    s = get_source_video(app_db.connection(), b.id)
    assert s.title == "标题" and s.error_code == "SOURCE_UNAVAILABLE"
    assert s.duplicate_of_source_id == a.id


def test_list_sources_for_project_pages_newest_first(
    app_db, project, make_source_video, frozen_clock
):
    a = make_source_video()
    frozen_clock.advance(1)
    b = make_source_video()
    frozen_clock.advance(1)
    c = make_source_video()
    conn = app_db.connection()
    assert [s.id for s in list_sources_for_project(conn, project.id, limit=2)] == [c.id, b.id]
    page2 = list_sources_for_project(conn, project.id, limit=2, after=(b.created_at, b.id))
    assert [s.id for s in page2] == [a.id]


def test_list_sources_filters_by_batch_and_status(app_db, project, make_source_video, make_batch):
    batch = make_batch()
    a = make_source_video(batch_id=batch.id)
    make_source_video()
    c = make_source_video(source_status="failed")
    conn = app_db.connection()
    assert [
        s.id for s in list_sources_for_project(conn, project.id, limit=9, batch_id=batch.id)
    ] == [a.id]
    assert [s.id for s in list_sources_for_project(conn, project.id, limit=9, status="failed")] == [
        c.id
    ]


def test_find_source_by_ref_is_project_scoped(app_db, project, make_project, make_source_video):
    ref = "https://www.bilibili.com/video/BV1GJ411x7h7"
    s = make_source_video(platform="bilibili", source_ref=ref)
    other = make_project()
    conn = app_db.connection()
    assert (
        find_source_by_ref(conn, project.id, platform=Platform.bilibili, source_ref=ref).id == s.id
    )
    assert find_source_by_ref(conn, other.id, platform=Platform.bilibili, source_ref=ref) is None


def test_mark_sources_status_is_conditional(app_db, make_source_video):
    a = make_source_video(source_status="downloading")
    b = make_source_video(source_status="downloaded")
    with app_db.transaction() as tx:
        changed = mark_sources_status(
            tx,
            from_status="downloading",
            to_status="failed",
            error_code=ErrorCode.SIDECAR_INTERRUPTED,
        )
    assert changed == [a.id]
    conn = app_db.connection()
    assert get_source_video(conn, a.id).error_code == "SIDECAR_INTERRUPTED"
    assert get_source_video(conn, b.id).source_status == "downloaded"
    with app_db.transaction() as tx:
        assert (
            mark_sources_status(
                tx, from_status="failed", to_status="queued", error_code=None, source_ids=[]
            )
            == []
        )


def test_set_extraction_config_source_hash_fills_null_without_revision_bump(
    app_db, make_source_video
):
    s = make_source_video()
    with app_db.transaction() as tx:
        upsert_extraction_config(
            tx,
            ExtractionConfig(
                source_video_id=s.id, revision=1, source_hash=None, updated_at=tx.now_iso
            ),
            expected_revision=None,
        )
        cfg = set_extraction_config_source_hash(tx, s.id, H)
        assert cfg.revision == 1 and cfg.source_hash == H
        assert set_extraction_config_source_hash(tx, s.id, H).revision == 1
        with pytest.raises(ValueError):
            set_extraction_config_source_hash(tx, s.id, "c" * 64)
        assert set_extraction_config_source_hash(tx, new_id(), H) is None
    assert get_extraction_config(app_db.connection(), s.id).source_hash == H


def test_get_artifact_by_path(app_db, project, make_artifact):
    art = make_artifact(kind="thumbnail", rel_path="sources/x/thumbnail.jpg", content=b"jpg")
    conn = app_db.connection()
    assert get_artifact_by_path(conn, project.id, "sources/x/thumbnail.jpg").id == art.id
    assert get_artifact_by_path(conn, project.id, "sources/x/other.jpg") is None


def test_get_tool_install(app_db):
    with app_db.transaction() as tx:
        t = insert_tool_install(
            tx,
            ToolInstall(
                id=new_id(),
                tool="yt-dlp",
                version="2026.11.01",
                sha256=H,
                path="tools/yt-dlp/2026.11.01/yt-dlp_macos",
                installed_at=tx.now_iso,
                is_active=False,
            ),
        )
    assert get_tool_install(app_db.connection(), t.id).version == "2026.11.01"


def test_settings_read_bundled_tools_dir_and_disabled_platforms(monkeypatch, tmp_path):
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", TOKEN)
    monkeypatch.setenv("FRAMEFLOW_APP_DATA", str(tmp_path))
    monkeypatch.setenv("FRAMEFLOW_BUNDLED_TOOLS_DIR", str(tmp_path / "tools"))
    monkeypatch.setenv("FRAMEFLOW_DISABLED_PLATFORMS", "douyin, rednote")
    s = SidecarSettings.from_env()
    assert s.bundled_tools_dir == tmp_path / "tools"
    assert s.disabled_platforms == frozenset({Platform.douyin, Platform.rednote})
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", TOKEN)
    monkeypatch.setenv("FRAMEFLOW_DISABLED_PLATFORMS", "local")
    with pytest.raises(ConfigInvalid):
        SidecarSettings.from_env()
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", TOKEN)
    monkeypatch.setenv("FRAMEFLOW_DISABLED_PLATFORMS", "youtube")
    with pytest.raises(ConfigInvalid):
        SidecarSettings.from_env()


def test_memory_keystore_round_trip():
    k = MemoryKeyStore()
    assert k.get("a") is None
    k.set("a", "1")
    assert k.get("a") == "1"
    k.delete("a")
    k.delete("a")
    assert k.get("a") is None


@pytest.mark.parametrize(
    "exc,status,retryable",
    [
        (SourceReferenceInvalid("x", field="body.inputs.0"), 422, False),
        (SourceFailureError(ErrorCode.SOURCE_RATE_LIMITED, "x"), 502, True),
        (SourceFailureError(ErrorCode.SOURCE_NETWORK_ERROR, "x"), 502, True),
        (SourceFailureError(ErrorCode.SOURCE_AUTH_REQUIRED, "x"), 502, False),
        (ToolUpdateInProgress("x", job_id="j"), 409, False),
        (CredentialInvalid("x"), 422, False),
        (AssetInvalid("x"), 422, False),
    ],
)
def test_new_errors_have_fixed_status_and_retryable(exc, status, retryable):
    assert exc.status_code == status and exc.retryable is retryable


def test_source_failure_error_carries_suggestion_and_rejects_non_source_codes():
    e = SourceFailureError(
        ErrorCode.DUPLICATE_SOURCE, "dup", existing_source_id="s1", suggestion="x"
    )
    assert e.details == {"suggestion": "x", "existing_source_id": "s1"}
    with pytest.raises(ValueError):
        SourceFailureError(ErrorCode.NOT_FOUND, "x")


def test_sidecar_runs_the_job_worker_unless_disabled(monkeypatch, tmp_path):
    """M5: from_env defaults FRAMEFLOW_JOB_WORKER to on; only "0" disables it."""
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", TOKEN)
    monkeypatch.setenv("FRAMEFLOW_APP_DATA", str(tmp_path))
    monkeypatch.delenv("FRAMEFLOW_JOB_WORKER", raising=False)
    assert SidecarSettings.from_env().run_job_worker is True
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", TOKEN)
    monkeypatch.setenv("FRAMEFLOW_JOB_WORKER", "0")
    assert SidecarSettings.from_env().run_job_worker is False
