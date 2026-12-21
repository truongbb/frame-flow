import pytest
from extraction_fixtures import install_fake_model
from frameflow.api.routes.tools import get_model_registry
from frameflow.db.repositories.jobs import get_job


@pytest.fixture
def models_client(api_client, fake_registry):
    api_client.app.dependency_overrides[get_model_registry] = lambda: fake_registry
    yield api_client
    api_client.app.dependency_overrides.clear()


def test_get_models_lists_catalog_with_status_and_default(models_client):
    body = models_client.get("/models").json()["models"]
    assert [(m["model_id"], m["area"], m["status"], m["default"]) for m in body] == [
        ("fake-asr-1", "asr", "not_installed", True),
        ("fake-ocr-1", "ocr", "not_installed", True),
        ("fake-sep-1", "separation", "not_installed", True),
    ]


def test_install_unknown_model_404(models_client):
    r = models_client.post("/models/nope/install")
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"


def test_install_creates_project_less_job_and_is_idempotent(models_client, app_db):
    r1 = models_client.post("/models/fake-asr-1/install")
    r2 = models_client.post("/models/fake-asr-1/install")
    assert r1.status_code == r2.status_code == 202 and r1.json()["job_id"] == r2.json()["job_id"]
    job = get_job(app_db.connection(), r1.json()["job_id"])
    assert (job.kind, job.project_id, job.source_video_id, job.state) == (
        "model_install",
        None,
        None,
        "queued",
    )


def test_install_already_installed_returns_200_without_job(
    models_client, fake_registry, app_data_dir
):
    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
    r = models_client.post("/models/fake-asr-1/install")
    assert r.status_code == 200 and r.json() == {
        "model_id": "fake-asr-1",
        "status": "installed",
        "job_id": None,
    }


def test_get_models_shows_install_job_id_while_queued(models_client):
    job_id = models_client.post("/models/fake-ocr-1/install").json()["job_id"]
    states = {m["model_id"]: m for m in models_client.get("/models").json()["models"]}
    assert (
        states["fake-ocr-1"]["install_job_id"] == job_id
        and states["fake-asr-1"]["install_job_id"] is None
    )


def test_capabilities_lists_live_model_states(
    app_context, sidecar_settings, fake_registry, app_data_dir
):
    from fastapi.testclient import TestClient
    from frameflow.api.app import create_app

    with TestClient(
        create_app(sidecar_settings, context=app_context),
        headers={"Authorization": f"Bearer {sidecar_settings.api_token}"},
        client=("127.0.0.1", 50000),
    ) as c:
        # Startup installs the production registry; point the live provider at the fake one.
        app_context.probes.set_models_provider(fake_registry.list_states)
        before = {m["model_id"]: m["status"] for m in c.get("/capabilities").json()["models"]}
        install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
        after = {m["model_id"]: m["status"] for m in c.get("/capabilities").json()["models"]}
    assert before["fake-asr-1"] == "not_installed" and after["fake-asr-1"] == "installed"


def test_production_catalog_lists_pinned_models_as_not_installed(api_client):
    """The pinned production models are listed, none installed until the user installs."""
    models = api_client.get("/models").json()["models"]
    assert {m["model_id"] for m in models} == {
        "rapidocr-ppocrv4-zh",
        "faster-whisper-large-v3-turbo",
        "hdemucs-high-musdb-plus",
        "f5-tts-vi-vivoice",
        "vizipvoice-vi",
        "vieneu-tts-v3-turbo",
    }
    assert {m["area"] for m in models} == {"ocr", "asr", "separation", "tts"}
    assert {m["status"] for m in models} == {"not_installed"}


def test_install_repairs_same_size_corruption(models_client, fake_registry, app_data_dir):
    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)
    weights = fake_registry.require_installed("fake-asr-1") / "vocab.txt"
    weights.write_bytes(bytes(reversed(weights.read_bytes())) or b"x")  # same length, wrong hash
    assert fake_registry.state("fake-asr-1").status == "installed"  # size check only
    r = models_client.post("/models/fake-asr-1/install")
    assert r.status_code == 202 and r.json()["status"] == "installing" and r.json()["job_id"]


def test_install_repairs_unreadable_weights(
    models_client, fake_registry, app_data_dir, monkeypatch
):
    from frameflow.media.models import registry as module

    install_fake_model(fake_registry, "fake-asr-1", app_data_dir=app_data_dir)

    def unreadable(path):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(module, "sha256_file", unreadable)
    assert fake_registry.is_intact("fake-asr-1") is False
    r = models_client.post("/models/fake-asr-1/install")
    assert r.status_code == 202 and r.json()["status"] == "installing"
