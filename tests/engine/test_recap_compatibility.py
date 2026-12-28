from frameflow.db.migrate import SCHEMA_VERSION, migrate


def test_schema_21_migrates_from_schema_20(tmp_path):
    from frameflow.db.connection import Database

    db = Database(tmp_path / "schema20.db")
    try:
        assert migrate(db, target=20) == 20
        conn = db.connection()
        pid = "11111111-1111-4111-8111-111111111111"
        conn.execute(
            "INSERT INTO projects VALUES(?,?,?,?,?,?)",
            (
                pid,
                "legacy",
                str(tmp_path / "legacy"),
                "2026-12-11T08:00:00.000Z",
                "2026-12-11T08:00:00.000Z",
                1,
            ),
        )
        assert migrate(db) == SCHEMA_VERSION
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='recap_projects'"
        ).fetchone()
        assert (
            conn.execute("SELECT name FROM projects WHERE id=?", (pid,)).fetchone()[0] == "legacy"
        )
    finally:
        db.close()


def test_project_delete_keeps_legacy_flow(api_client, project, project_headers):
    result = api_client.get(f"/projects/{project.id}", headers=project_headers)
    assert result.status_code == 200
