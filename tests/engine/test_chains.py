import pytest
from frameflow.db.repositories.batches import get_batch
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import get_job, list_jobs
from frameflow.db.repositories.sources import get_source_video, list_sources_by_batch
from frameflow.domain.enums import JobState
from frameflow.domain.render import AudioMix, RenderSpecValue
from frameflow.errors import ErrorCode, InvalidStateTransition, NotFound, ValidationFailed
from frameflow.jobs.chains import (
    CHAIN_ORDER,
    chain_kinds,
    render_ready_sources,
    start_batch,
)
from frameflow.jobs.handlers import HandlerOutcome
from frameflow.jobs.service import retry_job
from frameflow.media.extraction.service import deferred_input_hash
from frameflow.services.source_view import build_source_summary, compute_source_review
from render_fixtures import RENDERER, build_render_ready_source


def _preset(make_preset, **kw):
    if "music_mode" in kw:
        kw["render_spec_defaults"] = RenderSpecValue(
            audio=AudioMix(music_mode=kw.pop("music_mode"))
        )
    return make_preset(**kw)


@pytest.mark.parametrize(
    "until,expected",
    [
        ("none", ["download"]),
        ("extracted", ["download", "proxy", "extract"]),
        ("voiced", ["download", "proxy", "extract", "translate", "tts"]),
        (
            "preview_rendered",
            ["download", "proxy", "extract", "translate", "tts", "preview_render"],
        ),
    ],
)
def test_chain_kinds_stop_at_auto_run_until(until, expected, make_preset):
    preset = make_preset(auto_run_until=until)
    assert chain_kinds(preset, source_status="queued") == expected


def test_no_preset_downloads_only():
    assert chain_kinds(None, source_status="queued") == ["download"]


@pytest.mark.parametrize(
    "separation,music,included",
    [
        ("auto", "background_only", True),
        ("required", "background_plus_vocals", True),
        ("required", "original", False),
        ("off", "background_only", False),
    ],
)
def test_chain_includes_separate_only_when_music_mode_needs_it(
    separation, music, included, make_preset
):
    preset = _preset(make_preset, separation=separation, music_mode=music)
    kinds = chain_kinds(preset, source_status="queued")
    assert ("separate" in kinds) == included
    assert kinds == [k for k in CHAIN_ORDER if k in kinds]


def test_downloaded_source_starts_at_proxy(make_preset):
    preset = make_preset(auto_run_until="extracted")
    assert chain_kinds(preset, source_status="downloaded") == ["proxy", "extract"]
    assert chain_kinds(make_preset(auto_run_until="none"), source_status="downloaded") == ["proxy"]


@pytest.fixture
def make_started_batch(app_db, make_preset, make_batch, make_source_video):
    def make(n=2, **preset_kw):
        preset = _preset(make_preset, **preset_kw)
        batch = make_batch(input_count=n, applied_preset=preset, preset_id=preset.id)
        sources = [make_source_video(batch_id=batch.id) for _ in range(n)]
        return batch, sources

    return make


def test_start_batch_links_chain_and_enqueues_only_first(app_db, project, make_started_batch):
    b, _ = make_started_batch()
    with app_db.transaction() as tx:
        r = start_batch(tx, batch_id=b.id, project_id=project.id)
    conn = app_db.connection()
    assert len(r.started) == 2 and r.skipped == []
    for s in r.started:
        jobs = [get_job(conn, j) for j in s.job_ids]
        assert [j.kind for j in jobs] == list(CHAIN_ORDER[:2]) + list(CHAIN_ORDER[3:])
        assert [j.next_job_id for j in jobs[:-1]] == s.job_ids[1:] and jobs[-1].next_job_id is None
        assert [j.state for j in jobs] == ["queued"] + ["created"] * (len(jobs) - 1)
        assert get_job_input(conn, jobs[-1].id) == {"snapshot_id": None, "purpose": "preview"}
    assert r.batch.status == "running" and r.batch.started_at is not None


def test_chain_uses_owner_factories(app_db, project, make_started_batch):
    b, (_src, _) = make_started_batch(separation="auto", music_mode="background_only")
    with app_db.transaction() as tx:
        r = start_batch(tx, batch_id=b.id, project_id=project.id)
    conn = app_db.connection()
    jobs = {get_job(conn, j).kind: get_job(conn, j) for j in r.started[0].job_ids}
    assert jobs["extract"].input_snapshot_hash == deferred_input_hash(
        jobs["extract"].source_video_id
    )
    assert get_job_input(conn, jobs["extract"].id) is None
    assert get_job_input(conn, jobs["translate"].id)["scope"] == "auto"
    assert get_job_input(conn, jobs["tts"].id)["kind"] == "tts"
    assert get_job_input(conn, jobs["separate"].id)["request"]["policy"] == "auto"


def test_start_batch_twice_is_invalid_transition(app_db, project, make_started_batch):
    b, _ = make_started_batch()
    with app_db.transaction() as tx:
        start_batch(tx, batch_id=b.id, project_id=project.id)
    with pytest.raises(InvalidStateTransition) as e, app_db.transaction() as tx:
        start_batch(tx, batch_id=b.id, project_id=project.id)
    assert e.value.status_code == 409


def test_start_batch_other_project_is_not_found(app_db, make_project, make_started_batch):
    b, _ = make_started_batch()
    other = make_project()
    with pytest.raises(NotFound), app_db.transaction() as tx:
        start_batch(tx, batch_id=b.id, project_id=other.id)


def test_failed_import_rows_are_skipped(app_db, project, make_started_batch, make_source_video):
    b, (ok, bad) = make_started_batch()
    from frameflow.db.repositories.sources import update_source_video

    with app_db.transaction() as tx:
        update_source_video(tx, bad.id, source_status="failed", error_code="SOURCE_UNAVAILABLE")
        r = start_batch(tx, batch_id=b.id, project_id=project.id)
    assert [s.source_id for s in r.started] == [ok.id]
    assert [(s.source_id, s.reason) for s in r.skipped] == [(bad.id, "failed_import")]


def test_source_with_active_job_is_skipped(app_db, project, make_started_batch):
    from frameflow.jobs.service import create_job, enqueue_job

    b, (busy, _) = make_started_batch()
    with app_db.transaction() as tx:
        j = create_job(
            tx,
            kind="extract",
            project_id=project.id,
            source_video_id=busy.id,
            input_snapshot_hash="a" * 64,
        )
        enqueue_job(tx, j.id)
        r = start_batch(tx, batch_id=b.id, project_id=project.id)
    assert [(s.source_id, s.reason) for s in r.skipped] == [(busy.id, "already_running")]


def _start(app_db, project, batch):
    with app_db.transaction() as tx:
        return start_batch(tx, batch_id=batch.id, project_id=project.id)


def test_full_chain_runs_to_preview_and_source_is_ready(
    app_db, project, worker, make_started_batch
):
    b, sources = make_started_batch()
    r = _start(app_db, project, b)
    worker.run_until_idle()
    conn = app_db.connection()
    for s in r.started:
        jobs = [get_job(conn, j) for j in s.job_ids]
        assert all(j.state == "completed" for j in jobs)
        assert [j.finished_at for j in jobs] == sorted(j.finished_at for j in jobs)
    for src in sources:
        assert compute_source_review(conn, get_source_video(conn, src.id)).state == "ready"
    batch = get_batch(conn, b.id)
    assert batch.status == "completed" and batch.completed_count == 2 and batch.failed_count == 0


def test_chain_stops_on_waiting_review_for_that_source_only(
    app_db, project, worker, fake_handlers, make_started_batch
):
    b, (a, other) = make_started_batch()
    fake_handlers["extract"] = lambda ctx: (
        HandlerOutcome("waiting_review", error_code=ErrorCode.EXTRACTION_REPLACEMENT_PENDING)
        if ctx.job.source_video_id == a.id
        else HandlerOutcome("completed")
    )
    _start(app_db, project, b)
    worker.run_until_idle()
    conn = app_db.connection()
    downstream = [
        j
        for j in list_jobs(conn, source_video_id=a.id)
        if j.kind in ("translate", "tts", "preview_render")
    ]
    assert {j.state for j in downstream} == {"created"}
    assert all(j.state == "completed" for j in list_jobs(conn, source_video_id=other.id))
    assert get_batch(conn, b.id).status == "needs_review"


def test_failure_after_translation_marks_source_failed(
    app_db, project, worker, fake_handlers, make_started_batch
):
    b, (a, _other) = make_started_batch()

    def tts(ctx):
        if ctx.job.source_video_id == a.id:
            raise ValidationFailed("bad voice")
        return HandlerOutcome("completed")

    fake_handlers["tts"] = tts
    _start(app_db, project, b)
    worker.run_until_idle()
    conn = app_db.connection()
    preview = next(j for j in list_jobs(conn, source_video_id=a.id) if j.kind == "preview_render")
    assert preview.state == "created"
    assert compute_source_review(conn, get_source_video(conn, a.id)).state == "failed"
    batch = get_batch(conn, b.id)
    assert (batch.completed_count, batch.failed_count, batch.status) == (1, 1, "completed")


def test_retry_of_stopped_job_resumes_chain(
    app_db, project, worker, fake_handlers, make_started_batch
):
    b, (a,) = make_started_batch(n=1)
    fake_handlers["extract"] = lambda ctx: HandlerOutcome(
        "waiting_review", error_code=ErrorCode.EXTRACTION_REPLACEMENT_PENDING
    )
    _start(app_db, project, b)
    worker.run_until_idle()
    conn = app_db.connection()
    extract = next(j for j in list_jobs(conn, source_video_id=a.id) if j.kind == "extract")
    assert extract.state == "waiting_review"
    fake_handlers["extract"] = lambda ctx: HandlerOutcome("completed")
    with app_db.transaction() as tx:
        retry_job(tx, extract.id, acknowledge_possible_charge=False)
    worker.run_once()
    translate = next(j for j in list_jobs(conn, source_video_id=a.id) if j.kind == "translate")
    assert get_job(conn, translate.id).state == "queued"
    worker.run_until_idle()
    assert all(j.state == "completed" for j in list_jobs(conn, source_video_id=a.id))
    assert get_batch(conn, b.id).status == "completed"


def test_all_failed_batch_is_failed(app_db, project, worker, fake_handlers, make_started_batch):
    b, _ = make_started_batch()
    fake_handlers["download"] = lambda ctx: HandlerOutcome(
        "failed", error_code=ErrorCode.SOURCE_UNAVAILABLE
    )
    _start(app_db, project, b)
    worker.run_until_idle()
    batch = get_batch(app_db.connection(), b.id)
    assert batch.status == "failed" and batch.failed_count == 2


def test_all_skipped_batch_is_failed(app_db, project, make_started_batch):
    from frameflow.db.repositories.sources import update_source_video

    b, sources = make_started_batch()
    with app_db.transaction() as tx:
        for s in sources:
            update_source_video(tx, s.id, source_status="failed", error_code="SOURCE_UNAVAILABLE")
    r = _start(app_db, project, b)
    assert r.batch.status == "failed" and r.started == []


@pytest.fixture
def ready_batch(app_db, project, worker, make_preset, make_batch, make_media, bundled_test_font):
    """Three render-ready sources in one batch whose extract chain has run (fakes)."""

    def make(*, attention_index=None):
        preset = make_preset(auto_run_until="extracted")
        batch = make_batch(input_count=3, applied_preset=preset, preset_id=preset.id)
        media = make_media("quadrants", seconds=4)
        built = [
            build_render_ready_source(app_db, project, media, batch_id=batch.id) for _ in range(3)
        ]
        ids = [r.source.id for r in built]

        def extract(ctx):
            if attention_index is not None and ctx.job.source_video_id == ids[attention_index]:
                return HandlerOutcome(
                    "waiting_review", error_code=ErrorCode.EXTRACTION_REPLACEMENT_PENDING
                )
            return HandlerOutcome("completed")

        worker.resolve_handler = {
            **{k: (lambda ctx: HandlerOutcome("completed")) for k in CHAIN_ORDER},
            "extract": extract,
        }.__getitem__
        _start(app_db, project, batch)
        worker.run_until_idle()
        return batch, built

    return make


@pytest.mark.requires_ffmpeg
def test_render_ready_creates_one_snapshot_per_ready_source(app_db, project, ready_batch):
    batch, built = ready_batch(attention_index=2)
    items = render_ready_sources(app_db, project=project, batch_id=batch.id, renderer=RENDERER)
    assert [i.source_id for i in items] == [r.source.id for r in built]
    assert all(i.job_id and i.snapshot_id and i.error_code is None for i in items[:2])
    assert items[2].error_code == "DEPENDENCIES_STALE" and items[2].affected_ids == [
        built[2].source.id
    ]
    conn = app_db.connection()
    for item in items[:2]:
        job = get_job(conn, item.job_id)
        assert job.kind == "render" and job.state == JobState.queued
        assert get_job_input(conn, job.id)["snapshot_id"] == item.snapshot_id
    assert get_batch(conn, batch.id).status == "running"


@pytest.mark.requires_ffmpeg
def test_render_ready_dependency_failure_does_not_abort_others(app_db, project, ready_batch):
    from render_fixtures import stale_voice

    batch, built = ready_batch()
    stale_voice(app_db, built[0].voice_artifacts[0])
    # The batch page counts only the videos this export will take.
    conn = app_db.connection()
    summaries = [
        build_source_summary(conn, s) for s in list_sources_by_batch(conn, batch.id)
    ]
    assert {s.source.id: (s.review.state, s.exportable) for s in summaries} == {
        built[0].source.id: ("ready", False),
        built[1].source.id: ("ready", True),
        built[2].source.id: ("ready", True),
    }
    items = render_ready_sources(
        app_db,
        project=project,
        batch_id=batch.id,
        renderer=RENDERER,
        source_ids=[built[0].source.id, built[1].source.id, "00000000-0000-4000-8000-000000000000"],
    )
    assert items[0].error_code == "DEPENDENCIES_STALE"
    assert built[0].segments[0].id in items[0].affected_ids and items[0].job_id is None
    assert items[1].job_id is not None and items[1].error_code is None
    assert items[2].error_code == "NOT_FOUND"
