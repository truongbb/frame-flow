import dataclasses
import sys

import pytest
from frameflow.api.capabilities import BackendAvailability
from frameflow.diagnostics import DiagnosticCode, collect_issues
from frameflow.ml_runtime import loader
from frameflow.ml_runtime.handler import enqueue_runtime_install
from frameflow.ml_runtime.layout import RuntimeStore
from frameflow.ml_runtime.loader import LoadResult, load_ml_runtime
from frameflow.ml_runtime.status import runtime_status
from test_diagnostics import inputs
from test_ml_runtime_store import LOCK, OTHER, install, make_bundle


@pytest.fixture(autouse=True)
def clean_loader_state(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(loader, "_DLL_HANDLES", [])
    monkeypatch.setattr(loader, "LOAD_RESULT", LoadResult("not_needed", None, None, None, None))
    monkeypatch.setattr(loader, "IMPORT_FAILURE", None)


def started(tmp_path, *, installed=False, lock=LOCK):
    bundle = make_bundle(tmp_path)
    store = RuntimeStore(tmp_path / "root")
    if installed:
        install(store, lock_id=lock)
    return load_ml_runtime(bundle, store.root), store


def status(load, **kw):
    args = {"import_failure": None, "active_job": None, "other_jobs_active": False} | kw
    return runtime_status(load, **args)


def test_status_precedence(tmp_path, app_db):
    assert status(LoadResult("not_needed", None, None, None, None)).state == "not_needed"
    load, _store = started(tmp_path / "missing")
    view = status(load)
    assert (view.state, view.download_bytes, view.job_id) == ("missing", 10, None)
    with app_db.transaction() as tx:
        job = enqueue_runtime_install(tx, load.bundle)
    assert status(load, active_job=job).state == "installing" and status(load, active_job=job).job_id == job.id
    loaded, _ = started(tmp_path / "loaded", installed=True)
    assert status(loaded).state == "installed"
    assert status(loaded, import_failure="ocr").state == "damaged"
    other, _ = started(tmp_path / "other", installed=True, lock=OTHER)
    assert status(other).state == "mismatch"
    damaged = dataclasses.replace(loaded, state="damaged", reason="file changed or missing: x")
    view = status(damaged)
    assert (view.state, view.detail) == ("damaged", "file changed or missing: x")


def test_restart_required_after_install_without_restart(tmp_path):
    load, store = started(tmp_path)
    assert status(load).state == "missing"
    install(store)  # the job finished while this engine kept running
    assert status(load).state == "restart_required"
    assert status(load, other_jobs_active=True).other_jobs_active is True


@pytest.fixture
def runtime_client(api_client, tmp_path):
    load, store = started(tmp_path)
    loader.LOAD_RESULT = load
    return api_client, load, store


def test_get_and_install_are_idempotent(runtime_client):
    client, _load, _ = runtime_client
    assert client.get("/runtime/ml").json()["state"] == "missing"
    r1, r2 = client.post("/runtime/ml/install"), client.post("/runtime/ml/install")
    assert r1.status_code == r2.status_code == 202
    assert r1.json()["job_id"] == r2.json()["job_id"] and r1.json()["state"] == "installing"
    assert client.get("/runtime/ml").json()["state"] == "installing"


def test_install_not_needed_is_rejected(api_client):
    r = api_client.post("/runtime/ml/install")
    assert r.status_code == 409 and r.json()["code"] == "INVALID_STATE_TRANSITION"
    assert api_client.get("/runtime/ml").json()["state"] == "not_needed"


def test_install_when_installed_returns_200_without_job(api_client, tmp_path):
    loader.LOAD_RESULT, _ = started(tmp_path, installed=True)
    r = api_client.post("/runtime/ml/install")
    assert r.status_code == 200 and r.json()["state"] == "installed" and r.json()["job_id"] is None


def test_verify_detects_same_size_content_change(api_client, tmp_path):
    loader.LOAD_RESULT, store = started(tmp_path, installed=True)
    ok = api_client.post("/runtime/ml/verify").json()
    assert ok["ok"] is True and ok["checked_files"] == 2
    target = store.generation_path(store.read_pointer()) / "site-packages/torch/__init__.py"
    target.write_bytes(b"y = 2\n")  # same size as "x = 1\n"
    bad = api_client.post("/runtime/ml/verify").json()
    assert bad["ok"] is False and "torch/__init__.py" in bad["detail"]
    assert api_client.get("/runtime/ml").json()["state"] == "damaged"


def test_import_failure_in_backend_marks_runtime_damaged(api_client, tmp_path):
    from frameflow.errors import BackendUnavailable
    from frameflow.media.extraction.backends import BackendRegistry
    from frameflow.media.models.catalog import MODEL_CATALOG

    loader.LOAD_RESULT, _ = started(tmp_path, installed=True)
    registry = BackendRegistry()

    def factory(spec, model_dir, device):
        raise ImportError("libtorch missing")

    spec = next(s for s in MODEL_CATALOG if s.area == "ocr")
    registry.register("ocr", spec.backend, factory, import_name="json")
    with pytest.raises(BackendUnavailable):
        registry.load_ocr(spec, tmp_path)
    assert api_client.get("/runtime/ml").json()["state"] == "damaged"


def test_diagnostics_collapse_missing_runtime_into_one_issue():
    missing = BackendAvailability(status="unavailable", detail="not installed")
    issues = collect_issues(
        inputs(ml_runtime_state="missing", backends={"ocr": missing, "asr": missing, "separation": missing})
    )
    runtime = [i for i in issues if i.area == "runtime" and i.code == DiagnosticCode.BACKEND_UNAVAILABLE]
    assert [i.summary for i in runtime] == ["Local processing libraries are not installed."]
    assert runtime[0].action == "Install them in Settings → Models."
    assert not [i for i in issues if i.area in ("ocr", "asr", "separation")]
    damaged = collect_issues(inputs(ml_runtime_state="damaged"))
    assert [i.summary for i in damaged if i.area == "runtime"] == ["Local processing libraries are damaged."]


def test_reinstall_after_damaged_start_reaches_restart_required(tmp_path):
    load, store = started(tmp_path, installed=True)
    (store.generation_path(store.read_pointer()) / "site-packages/torch/__init__.py").unlink()
    damaged = load_ml_runtime(load.bundle.bundle_dir, store.root)
    assert status(damaged).state == "damaged"
    install(store)  # Reinstall finished while this engine kept running
    assert status(damaged).state == "restart_required"


def test_reinstall_after_import_failure_reaches_restart_required(tmp_path):
    loaded, store = started(tmp_path, installed=True)
    assert status(loaded, import_failure="ocr").state == "damaged"
    install(store)
    assert status(loaded, import_failure="ocr").state == "restart_required"


def test_status_verifies_a_pending_generation_once(tmp_path, monkeypatch):
    from frameflow.ml_runtime import status as status_module

    load, store = started(tmp_path)
    install(store)
    calls = []
    real = status_module.verify_generation
    monkeypatch.setattr(status_module, "verify_generation", lambda s, p: calls.append(p) or real(s, p))
    assert [status(load).state for _ in range(3)] == ["restart_required"] * 3
    assert len(calls) == 1


def test_status_rechecks_files_after_the_cache_expires(tmp_path, monkeypatch):
    from frameflow.ml_runtime import status as status_module

    load, store = started(tmp_path)
    install(store)
    now = [1000.0]
    monkeypatch.setattr(status_module.time, "monotonic", lambda: now[0])
    assert status(load).state == "restart_required"
    (store.generation_path(store.read_pointer()) / "site-packages/torch/__init__.py").unlink()
    assert status(load).state == "restart_required"  # within the cache window
    now[0] += status_module.VERIFY_TTL_S + 1
    assert status(load).state == "damaged"
