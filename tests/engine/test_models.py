import json

import httpx
import pytest
from extraction_fixtures import (
    FAKE_CATALOG,
    FakeDownloader,
    install_fake_model,
    make_handler_ctx,
    make_install_ctx,
)
from frameflow.config import SidecarSettings
from frameflow.db.repositories.jobs import get_job
from frameflow.errors import (
    AttemptFenceRejected,
    ConfigInvalid,
    ModelChecksumMismatch,
    ModelDiskSpaceLow,
    ModelDownloadFailed,
    ModelNotInstalled,
)
from frameflow.jobs.handlers import CancelToken, HandlerOutcome, JobCancelled
from frameflow.jobs.service import cancel_job
from frameflow.media.models import install as install_module
from frameflow.media.models.handler import ModelInstallHandler, enqueue_model_install
from frameflow.media.models.install import HttpsDownloader, install_model, prepare_model_install
from frameflow.media.models.registry import ModelRegistry


@pytest.fixture(autouse=True)
def _plenty_of_disk(monkeypatch):
    """Existing install tests must not depend on the host's real free space."""
    monkeypatch.setattr(install_module, "free_disk_bytes", lambda p: 1 << 40)


def ctx_for(fake_registry, app_data_dir, model_id):
    return make_install_ctx(
        fake_registry.db, model_id, app_data_dir=app_data_dir, registry=fake_registry
    )


def test_settings_models_dir_default_and_env(app_data_dir, monkeypatch, tmp_path):
    s = SidecarSettings(app_data_dir=app_data_dir, api_token="t" * 43, allowed_origins=())
    assert s.models_dir == app_data_dir / "models"
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", "t" * 43)
    monkeypatch.setenv("FRAMEFLOW_APP_DATA", str(app_data_dir))
    monkeypatch.setenv("FRAMEFLOW_MODELS_DIR", str(tmp_path / "m"))
    assert SidecarSettings.from_env().models_dir == tmp_path / "m"
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", "t" * 43)
    monkeypatch.setenv("FRAMEFLOW_MODELS_DIR", "relative/models")
    with pytest.raises(ConfigInvalid):
        SidecarSettings.from_env()


def test_list_states_reports_not_installed_installed_and_corrupt(fake_registry, app_data_dir):
    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
    install_fake_model(fake_registry, "fake-ocr-1", app_data_dir=app_data_dir)
    (fake_registry.require_installed("fake-ocr-1") / "model.onnx").unlink()
    states = {s.model_id: s.status for s in fake_registry.list_states()}
    assert states == {
        "fake-asr-1": "installed",
        "fake-ocr-1": "corrupt",
        "fake-sep-1": "not_installed",
    }


def test_install_downloads_verifies_and_writes_manifest_last(fake_registry, app_data_dir, tmp_path):
    seen = []
    state = install_model(
        fake_registry,
        "fake-asr-1",
        ctx=ctx_for(fake_registry, app_data_dir, "fake-asr-1"),
        downloader=FakeDownloader.for_catalog(FAKE_CATALOG),
        staging_dir=tmp_path / "stg",
        cancel=CancelToken(),
        progress=seen.append,
    )
    assert state.status == "installed" and seen[-1] == 1.0
    manifest = fake_registry.require_installed("fake-asr-1") / ".installed.json"
    assert json.loads(manifest.read_text())["model_id"] == "fake-asr-1"
    assert not (tmp_path / "stg" / "fake-asr-1").exists()


def test_install_checksum_mismatch_leaves_no_installed_model(fake_registry, app_data_dir, tmp_path):
    dl = FakeDownloader.for_catalog(FAKE_CATALOG, corrupt={"fake-asr-1"})
    with pytest.raises(ModelChecksumMismatch):
        install_model(
            fake_registry,
            "fake-asr-1",
            ctx=ctx_for(fake_registry, app_data_dir, "fake-asr-1"),
            downloader=dl,
            staging_dir=tmp_path / "stg",
            cancel=CancelToken(),
            progress=lambda f: None,
        )
    assert fake_registry.state("fake-asr-1").status == "not_installed"
    models = fake_registry.models_dir
    assert (
        not models.exists()
        or [p.name for p in models.iterdir() if not p.name.startswith(".")] == []
    )
    assert not (tmp_path / "stg" / "fake-asr-1").exists()


def test_cancel_after_checksum_before_activation_cannot_change_model_pointer(
    fake_registry, app_data_dir, tmp_path, monkeypatch
):
    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
    old = fake_registry.pin("fake-asr-1")
    ctx = ctx_for(fake_registry, app_data_dir, "fake-asr-1")
    from frameflow.media.models import install as module

    real = module.prepare_model_install

    def prepare_then_cancel(*args, **kwargs):
        prepared = real(*args, **kwargs)
        with fake_registry.db.transaction() as tx:
            cancel_job(tx, ctx.job.id)
        return prepared

    monkeypatch.setattr(module, "prepare_model_install", prepare_then_cancel)
    with pytest.raises(AttemptFenceRejected):
        install_model(
            fake_registry,
            "fake-asr-1",
            ctx=ctx,
            downloader=FakeDownloader.for_catalog(FAKE_CATALOG),
            staging_dir=tmp_path / "stg",
            cancel=CancelToken(),
            progress=lambda f: None,
        )
    assert fake_registry.pin("fake-asr-1") == old
    assert fake_registry.require_pinned(old).is_dir()


@pytest.mark.parametrize("crash_at", ["after_prepare", "after_commit"])
def test_model_install_crash_before_or_after_activation_never_removes_usable_generation(
    fake_registry, app_data_dir, tmp_path, monkeypatch, crash_at
):
    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
    old = fake_registry.pin("fake-asr-1")
    ctx = ctx_for(fake_registry, app_data_dir, "fake-asr-1")
    from frameflow.media.models import install as module

    class Crash(BaseException):
        pass

    if crash_at == "after_prepare":
        real = module.prepare_model_install

        def crash(*a, **k):
            real(*a, **k)
            raise Crash()

        monkeypatch.setattr(module, "prepare_model_install", crash)
    else:
        real_activate = module.activate_model_install

        def activate_then_crash(tx, prepared, **kw):
            real_activate(tx, prepared, **kw)
            tx.after_commit(lambda: (_ for _ in ()).throw(Crash()))

        monkeypatch.setattr(module, "activate_model_install", activate_then_crash)
    with pytest.raises(Crash):
        install_model(
            fake_registry,
            "fake-asr-1",
            ctx=ctx,
            downloader=FakeDownloader.for_catalog(FAKE_CATALOG),
            staging_dir=tmp_path / "stg",
            cancel=CancelToken(),
            progress=lambda f: None,
        )
    fresh = ModelRegistry(fake_registry.models_dir, FAKE_CATALOG, db=fake_registry.db)
    assert fresh.state("fake-asr-1").status == "installed"
    if crash_at == "after_prepare":
        assert fresh.pin("fake-asr-1") == old
    else:
        assert fresh.pin("fake-asr-1").generation_rel_path != old.generation_rel_path
        assert fresh.require_pinned(old).is_dir()  # previous generation still intact


def test_install_cancel_keeps_previous_install(fake_registry, app_data_dir, tmp_path):
    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
    old = fake_registry.pin("fake-asr-1")
    token = CancelToken()
    dl = FakeDownloader.for_catalog(FAKE_CATALOG)
    dl.before_fetch = lambda url: token.cancel()
    with pytest.raises(JobCancelled):
        install_model(
            fake_registry,
            "fake-asr-1",
            ctx=ctx_for(fake_registry, app_data_dir, "fake-asr-1"),
            downloader=dl,
            staging_dir=tmp_path / "stg",
            cancel=token,
            progress=lambda f: None,
        )
    assert fake_registry.pin("fake-asr-1") == old


def test_reinstall_over_corrupt_install_replaces_it(fake_registry, app_data_dir):
    install_fake_model(fake_registry, "fake-ocr-1", app_data_dir=app_data_dir)
    (fake_registry.require_installed("fake-ocr-1") / "model.onnx").write_bytes(b"x")
    assert fake_registry.state("fake-ocr-1").status == "corrupt"
    install_fake_model(fake_registry, "fake-ocr-1", app_data_dir=app_data_dir)
    assert fake_registry.state("fake-ocr-1").status == "installed"


def test_require_installed_reports_status(fake_registry):
    with pytest.raises(ModelNotInstalled) as e:
        fake_registry.require_installed("fake-asr-1")
    assert e.value.details == {"model_id": "fake-asr-1", "status": "not_installed"}


def test_require_pinned_detects_tampered_weights(fake_registry, app_data_dir):
    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
    pinned = fake_registry.pin("fake-asr-1")
    (fake_registry.require_pinned(pinned) / "vocab.txt").write_bytes(b"VOCAB")
    with pytest.raises(ModelNotInstalled):
        fake_registry.require_pinned(pinned)


def test_https_downloader_rejects_http_redirect_and_oversize(tmp_path):
    def handler(request):
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "http://evil.example/x"})
        return httpx.Response(200, content=b"0123456789")

    dl = HttpsDownloader(
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    )
    with pytest.raises(ModelDownloadFailed):
        dl.fetch(
            "http://m.example/x",
            tmp_path / "a",
            expected_size=10,
            cancel=CancelToken(),
            progress=lambda n: None,
        )
    with pytest.raises(ModelDownloadFailed):
        dl.fetch(
            "https://m.example/redirect",
            tmp_path / "b",
            expected_size=10,
            cancel=CancelToken(),
            progress=lambda n: None,
        )
    with pytest.raises(ModelDownloadFailed):
        dl.fetch(
            "https://m.example/x",
            tmp_path / "c",
            expected_size=5,
            cancel=CancelToken(),
            progress=lambda n: None,
        )
    dl.fetch(
        "https://m.example/x",
        tmp_path / "d",
        expected_size=10,
        cancel=CancelToken(),
        progress=lambda n: None,
    )
    assert (tmp_path / "d").read_bytes() == b"0123456789"


def test_model_install_handler_completes_project_less_job(app_db, fake_registry, app_data_dir):
    with app_db.transaction() as tx:
        job = enqueue_model_install(tx, "fake-sep-1", registry=fake_registry)
    ctx = make_handler_ctx(app_db, job, app_data_dir=app_data_dir)
    assert ctx.project_root == ctx.app_data_dir
    out = ModelInstallHandler(fake_registry, FakeDownloader.for_catalog(FAKE_CATALOG))(ctx)
    assert out == HandlerOutcome(state="completed")
    assert fake_registry.state("fake-sep-1").status == "installed"
    staging = fake_registry.models_dir / ".staging" / job.id
    assert not any(p.is_file() for p in staging.rglob("*"))


def test_enqueue_model_install_is_idempotent_while_active(app_db, fake_registry):
    with app_db.transaction() as tx:
        a = enqueue_model_install(tx, "fake-asr-1", registry=fake_registry)
        b = enqueue_model_install(tx, "fake-asr-1", registry=fake_registry)
        c = enqueue_model_install(tx, "fake-ocr-1", registry=fake_registry)
    assert a.id == b.id != c.id
    assert get_job(app_db.connection(), a.id).state == "queued"


def test_prepare_never_reuses_a_generation_directory(fake_registry, tmp_path):
    first = prepare_model_install(
        fake_registry,
        "fake-asr-1",
        downloader=FakeDownloader.for_catalog(FAKE_CATALOG),
        staging_dir=tmp_path / "s",
        cancel=CancelToken(),
        progress=lambda f: None,
    )
    second = prepare_model_install(
        fake_registry,
        "fake-asr-1",
        downloader=FakeDownloader.for_catalog(FAKE_CATALOG),
        staging_dir=tmp_path / "s",
        cancel=CancelToken(),
        progress=lambda f: None,
    )
    assert first.generation_rel_path != second.generation_rel_path
    assert fake_registry.generation_dir(first.generation_rel_path).is_dir()


def test_install_refuses_without_model_size_plus_one_gib(fake_registry, tmp_path):
    need = fake_registry.get_spec("fake-asr-1").size_bytes + 1024**3
    downloader = FakeDownloader.for_catalog(FAKE_CATALOG)
    seen = []

    def low(p):
        seen.append(p)
        return need - 1

    with pytest.raises(ModelDiskSpaceLow) as e:
        prepare_model_install(
            fake_registry,
            "fake-asr-1",
            downloader=downloader,
            staging_dir=tmp_path / "s",
            cancel=CancelToken(),
            progress=lambda f: None,
            free_bytes=low,
        )
    assert "GB" in str(e.value) and e.value.status_code == 409
    assert e.value.code == "MODEL_DISK_SPACE_LOW"
    assert downloader.urls == []
    assert not (tmp_path / "s").exists()
    assert seen == [tmp_path]  # nearest existing ancestor of the staging dir
    prepare_model_install(
        fake_registry,
        "fake-asr-1",
        downloader=downloader,
        staging_dir=tmp_path / "s",
        cancel=CancelToken(),
        progress=lambda f: None,
        free_bytes=lambda p: need,
    )
    assert downloader.urls


def test_extra_disk_bytes_counts_and_runtime_spec_is_not_double_counted(fake_registry, tmp_path):
    from dataclasses import replace

    spec = fake_registry.get_spec("fake-asr-1")
    extra = 5 * 1024**2
    base = spec.size_bytes + 1024**3
    with_extra = replace(spec, extra_disk_bytes=extra)
    from frameflow.media.models.install import check_install_space

    with pytest.raises(ModelDiskSpaceLow):
        check_install_space(with_extra, tmp_path / "x", lambda p: base + extra - 1)
    check_install_space(with_extra, tmp_path / "x", lambda p: base + extra)
    # The in-install check for a runtime spec excludes the already-spent allowance.
    check_install_space(with_extra, tmp_path / "x", lambda p: base, include_extra=False)


def test_handler_checks_space_before_install_and_downloads_nothing(
    app_db, fake_registry, app_data_dir
):
    with app_db.transaction() as tx:
        job = enqueue_model_install(tx, "fake-sep-1", registry=fake_registry)
    ctx = make_handler_ctx(app_db, job, app_data_dir=app_data_dir)
    downloader = FakeDownloader.for_catalog(FAKE_CATALOG)
    handler = ModelInstallHandler(fake_registry, downloader, free_bytes=lambda p: 0)
    with pytest.raises(ModelDiskSpaceLow):
        handler(ctx)
    assert downloader.urls == []
    assert fake_registry.state("fake-sep-1").status == "not_installed"
