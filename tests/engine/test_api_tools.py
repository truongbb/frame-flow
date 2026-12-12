import threading

from frameflow.db.repositories.jobs import get_job


def install_two(app_db, app_data_dir, fake_ytdlp, frozen_clock):
    # source_services already installed 2026.11.01 as active.
    frozen_clock.advance(1000)
    return fake_ytdlp.install(app_db, app_data_dir, version="2026.12.01")


def test_get_tools_reports_active_and_previous(
    api_client, app_db, app_data_dir, fake_ytdlp, frozen_clock
):
    newer = install_two(app_db, app_data_dir, fake_ytdlp, frozen_clock)
    body = api_client.get("/tools").json()["ytdlp"]
    assert body["active"]["id"] == newer.id and body["previous"]["version"] == "2026.11.01"
    assert [i["version"] for i in body["installs"]] == ["2026.12.01", "2026.11.01"]
    assert body["update_job"] is None


def test_post_update_enqueues_single_tool_update_job(api_client, app_db):
    a = api_client.post("/tools/yt-dlp/update")
    b = api_client.post("/tools/yt-dlp/update")
    assert a.status_code == b.status_code == 202 and a.json()["job_id"] == b.json()["job_id"]
    j = get_job(app_db.connection(), a.json()["job_id"])
    assert (j.kind, j.project_id, j.state) == ("tool_update", None, "queued")
    assert api_client.get("/tools").json()["ytdlp"]["update_job"]["id"] == j.id


def test_concurrent_update_posts_return_same_job_id(api_client, app_db):
    barrier = threading.Barrier(2)
    ids = []

    def post():
        barrier.wait()
        ids.append(api_client.post("/tools/yt-dlp/update").json()["job_id"])

    threads = [threading.Thread(target=post) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    rows = (
        app_db.connection().execute("SELECT COUNT(*) FROM jobs WHERE kind='tool_update'").fetchone()
    )
    assert len(set(ids)) == 1 and rows[0] == 1


def test_update_enqueue_during_rollback_cannot_race_activation(
    api_client, app_db, app_data_dir, fake_ytdlp, frozen_clock, monkeypatch
):
    from frameflow.tools import update as update_module

    install_two(app_db, app_data_dir, fake_ytdlp, frozen_clock)
    entered = threading.Event()
    release = threading.Event()
    real_smoke = update_module._smoke

    def slow_smoke(run, argv, expected):
        entered.set()
        release.wait(5)
        return real_smoke(run, argv, expected)

    monkeypatch.setattr(update_module, "_smoke", slow_smoke)
    results = {}
    t = threading.Thread(
        target=lambda: results.setdefault("rb", api_client.post("/tools/yt-dlp/rollback"))
    )
    t.start()
    entered.wait(5)
    u = threading.Thread(
        target=lambda: results.setdefault("up", api_client.post("/tools/yt-dlp/update"))
    )
    u.start()
    release.set()
    t.join()
    u.join()
    assert results["rb"].status_code == 200
    assert results["rb"].json()["ytdlp"]["active"]["version"] == "2026.11.01"
    assert results["up"].status_code == 202
    rows = (
        app_db.connection().execute("SELECT COUNT(*) FROM jobs WHERE kind='tool_update'").fetchone()
    )
    assert rows[0] == 1


def test_post_rollback_switches_active(api_client, app_db, app_data_dir, fake_ytdlp, frozen_clock):
    install_two(app_db, app_data_dir, fake_ytdlp, frozen_clock)
    r = api_client.post("/tools/yt-dlp/rollback")
    assert r.status_code == 200 and r.json()["ytdlp"]["active"]["version"] == "2026.11.01"
    assert r.json()["ytdlp"]["previous"]["version"] == "2026.12.01"


def test_post_rollback_without_previous_409(api_client):
    r = api_client.post("/tools/yt-dlp/rollback")
    assert r.status_code == 409 and r.json()["code"] == "TOOL_ROLLBACK_UNAVAILABLE"


def test_post_rollback_while_update_queued_409(
    api_client, app_db, app_data_dir, fake_ytdlp, frozen_clock
):
    install_two(app_db, app_data_dir, fake_ytdlp, frozen_clock)
    job_id = api_client.post("/tools/yt-dlp/update").json()["job_id"]
    r = api_client.post("/tools/yt-dlp/rollback")
    assert r.status_code == 409 and r.json()["code"] == "TOOL_UPDATE_IN_PROGRESS"
    assert r.json()["details"]["job_id"] == job_id


def test_health_reports_version_after_rollback(
    api_client, app_db, app_data_dir, fake_ytdlp, frozen_clock
):
    install_two(app_db, app_data_dir, fake_ytdlp, frozen_clock)
    assert api_client.get("/health").json()["ytdlp_version"] == "2026.12.01"
    api_client.post("/tools/yt-dlp/rollback")
    assert api_client.get("/health").json()["ytdlp_version"] == "2026.11.01"
