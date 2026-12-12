import os
from pathlib import Path

import pytest
from extraction_fixtures import FakeAsrBackend, FakeOcrBackend, fake_backends
from frameflow.errors import BackendUnavailable, ErrorCode
from frameflow.media.extraction.backends import BackendRegistry, default_backend_registry


def test_registry_loads_backend_named_by_spec(fake_registry):
    backend = fake_backends().load_ocr(fake_registry.get_spec("fake-ocr-1"), Path("/m"))
    assert isinstance(backend, FakeOcrBackend) and backend.used.model_id == "fake-ocr-1"


def test_unknown_backend_raises_backend_unavailable(fake_registry):
    with pytest.raises(BackendUnavailable) as e:
        BackendRegistry().load_ocr(fake_registry.get_spec("fake-ocr-1"), Path("/m"))
    assert e.value.code == ErrorCode.BACKEND_UNAVAILABLE and e.value.status_code == 503


def test_area_mismatch_is_unavailable(fake_registry):
    with pytest.raises(BackendUnavailable):
        fake_backends().load_ocr(fake_registry.get_spec("fake-asr-1"), Path("/m"))


def test_factory_import_error_is_backend_unavailable(fake_registry):
    reg = BackendRegistry()

    def factory(spec, path, device):
        raise ImportError("no module named engine")

    reg.register("ocr", "fake-ocr", factory, import_name="json")
    with pytest.raises(BackendUnavailable):
        reg.load_ocr(fake_registry.get_spec("fake-ocr-1"), Path("/m"))


def test_availability_missing_library_is_unavailable(fake_registry):
    reg = BackendRegistry()
    reg.register("ocr", "fake-ocr", lambda *a: None, import_name="frameflow_no_such_module_xyz")
    a = reg.availability("ocr", fake_registry)
    assert (a.status, a.detail) == ("unavailable", "not installed")


def test_availability_without_installed_model_is_unavailable(fake_registry):
    a = fake_backends().availability("asr", fake_registry)
    assert (a.status, a.detail) == ("unavailable", "model not installed")


def test_availability_with_installed_model_is_unverified(fake_registry, installed):
    installed("fake-asr-1")
    a = fake_backends().availability("asr", fake_registry)
    assert (a.status, a.backend) == ("unverified", "fake-asr")


def test_asr_cuda_failure_falls_back_to_cpu_with_warning(fake_registry):
    reg = BackendRegistry()
    calls = []

    def factory(spec, path, device):
        calls.append(device)
        if device != "cpu":
            raise RuntimeError("CUDA driver missing")
        return FakeAsrBackend([])

    reg.register("asr", "fake-asr", factory, import_name="json")
    _, warnings = reg.load_asr(fake_registry.get_spec("fake-asr-1"), Path("/m"), device="auto")
    assert calls == ["auto", "cpu"] and warnings == ["cuda_fallback_cpu"]
    with pytest.raises(BackendUnavailable):
        reg.load_asr(fake_registry.get_spec("fake-asr-1"), Path("/m"), device="mps")


def test_default_registry_imports_without_optional_engines():
    reg = default_backend_registry()
    assert {k[0] for k in reg._entries} == {"ocr", "asr", "separation"}


@pytest.mark.skipif(
    not os.environ.get("FRAMEFLOW_TEST_MODELS_DIR"), reason="opt-in: real installed models"
)
def test_selected_adapters_load_from_local_dir_only():
    pytest.skip("No production model is pinned in MODEL_CATALOG yet (Phase-0 gate)")
