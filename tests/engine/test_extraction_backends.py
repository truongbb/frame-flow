import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from extraction_fixtures import FakeAsrBackend, FakeOcrBackend, fake_backends
from frameflow.errors import BackendUnavailable, ErrorCode
from frameflow.media.extraction.backends import BackendRegistry, default_backend_registry
from frameflow.media.extraction.backends.rapidocr import RapidOcrBackend


def test_default_registry_starts_before_optional_numpy_is_installed():
    result = subprocess.run(
        [sys.executable, "-c", """
import sys
sys.modules['numpy'] = None
from frameflow.media.extraction.backends import default_backend_registry
registry = default_backend_registry()
assert registry is not None
"""],
        check=False, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr


def _ocr_box(x, y, width, height, text, confidence):
    return ([[x, y], [x + width, y], [x + width, y + height], [x, y + height]], text, confidence)


def test_subtitle_detection_follows_captions_outside_initial_region():
    from frameflow.domain.types import NormalizedRect

    backend = object.__new__(RapidOcrBackend)
    region = NormalizedRect(x=0.1, y=0.64, width=0.8, height=0.10)
    for y in (650, 780, 480):
        boxes = [
            _ocr_box(20, 20, 100, 20, "Watermark", 0.99),
            _ocr_box(150, y, 700, 30, "Hôm nay chúng ta cùng nấu ăn", 0.95),
            _ocr_box(200, y + 35, 600, 25, "今天我们一起做饭", 0.96),
        ]
        backend._engine = lambda image, detected=boxes: (detected, None)
        result = backend.recognize_subtitles(np.zeros((1000, 1000), dtype=np.uint8), region)
        assert result.text == "Hôm nay chúng ta cùng nấu ăn"


def test_subtitle_detection_keeps_chinese_only_captions_for_translation():
    from frameflow.domain.types import NormalizedRect

    backend = object.__new__(RapidOcrBackend)
    backend._engine = lambda image: ([_ocr_box(150, 780, 700, 30, "今天我们一起做饭", 0.96)], None)
    result = backend.recognize_subtitles(
        np.zeros((1000, 1000), dtype=np.uint8),
        NormalizedRect(x=0.1, y=0.64, width=0.8, height=0.10),
    )
    assert result.text == "今天我们一起做饭"


def test_subtitle_band_does_not_absorb_large_printed_text_below_caption():
    from frameflow.domain.types import NormalizedRect

    backend = object.__new__(RapidOcrBackend)
    # Actual boxes from sampled frame 47 of the moving-caption QA clip.
    boxes = [
        _ocr_box(271, 976, 176, 45, "这个是包菜", .998),
        _ocr_box(400, 1103, 181, 93, "椒", .56),
    ]
    backend._engine = lambda image: (boxes, None)
    result = backend.recognize_subtitles(
        np.zeros((1280, 720), dtype=np.uint8),
        NormalizedRect(x=.095, y=.617, width=.839, height=.077),
    )
    assert result.text == "这个是包菜"
    assert backend.last_subtitle_bounds.height < .06


def test_rapidocr_reads_jittered_boxes_in_rows_then_left_to_right():
    backend = object.__new__(RapidOcrBackend)
    boxes = [
        _ocr_box(100, 25, 90, 10, "不要太好吃", 0.8),
        _ocr_box(120, 10, 30, 10, "一下", 0.9),
        _ocr_box(0, 27, 70, 10, "简直", 1.0),
        _ocr_box(0, 12, 110, 10, "槐花里面我妈还用辣椒油拌了", 0.7),
    ]
    backend._engine = lambda image: (boxes, None)
    result = backend.recognize(np.zeros((50, 200), dtype=np.uint8))
    assert result.text == "槐花里面我妈还用辣椒油拌了 一下\n简直 不要太好吃"
    assert result.confidence == pytest.approx(0.85)


def test_rapidocr_does_not_join_close_but_distinct_rows_or_blank_boxes():
    backend = object.__new__(RapidOcrBackend)
    boxes = [
        _ocr_box(0, 22, 90, 10, "Second row", 0.6),
        _ocr_box(100, 8, 20, 30, " ", 0.1),
        _ocr_box(0, 10, 90, 10, "First row", 0.9),
    ]
    backend._engine = lambda image: (boxes, None)
    result = backend.recognize(np.zeros((50, 200), dtype=np.uint8))
    assert result.text == "First row\nSecond row"
    assert result.confidence == pytest.approx(0.75)


def test_rapidocr_row_jitter_does_not_chain_into_the_next_row():
    backend = object.__new__(RapidOcrBackend)
    boxes = [
        _ocr_box(0, 18, 100, 10, "Next row", 0.9),
        _ocr_box(110, 14, 50, 10, "ending", 0.9),
        _ocr_box(0, 10, 100, 10, "First row", 0.9),
    ]
    backend._engine = lambda image: (boxes, None)
    result = backend.recognize(np.zeros((50, 200), dtype=np.uint8))
    assert result.text == "First row ending\nNext row"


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


def test_faster_whisper_gets_decoded_samples_not_a_path(tmp_path):
    """faster-whisper's own decoder breaks on newer PyAV (open() lost metadata_errors);
    the adapter hands it already-decoded 16 kHz float32 samples instead of a file path."""
    import wave
    from types import SimpleNamespace

    from frameflow.media.extraction.backends.faster_whisper import FasterWhisperBackend

    wav_path = tmp_path / "a.wav"
    pcm = np.array([0, 16384, -16384, 32767, -32768], dtype="<i2")
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm.tobytes())

    seen = {}

    class FakeModel:
        def transcribe(self, audio, **kwargs):
            seen["audio"] = audio
            seg = SimpleNamespace(start=0.0, end=0.0003, text=" 你好 ", avg_logprob=0.0)
            return iter([seg]), SimpleNamespace(duration=0.0003)

    backend = object.__new__(FasterWhisperBackend)
    backend._model = FakeModel()
    cues = backend.transcribe(
        wav_path,
        language="zh",
        cancel=SimpleNamespace(raise_if_cancelled=lambda: None),
        progress=lambda f: None,
    )

    audio = seen["audio"]
    assert isinstance(audio, np.ndarray) and audio.dtype == np.float32
    assert audio.shape == (5,)
    assert np.allclose(audio, [0.0, 0.5, -0.5, 32767 / 32768, -1.0])
    assert cues[0].text == "你好"


def test_faster_whisper_rejects_wav_that_is_not_16k_mono_pcm16(tmp_path):
    import wave
    from types import SimpleNamespace

    from frameflow.media.extraction.backends.faster_whisper import FasterWhisperBackend

    wav_path = tmp_path / "b.wav"
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0\0\0\0")
    backend = object.__new__(FasterWhisperBackend)
    backend._model = SimpleNamespace(transcribe=lambda *a, **k: pytest.fail("must not transcribe"))
    with pytest.raises(ValueError, match="16 kHz mono"):
        backend.transcribe(
            wav_path,
            language="zh",
            cancel=SimpleNamespace(raise_if_cancelled=lambda: None),
            progress=lambda f: None,
        )


# --- Whisper on a GPU that cannot really be used --------------------------------------------
# Seen on Windows with an NVIDIA card but no CUDA toolkit: the model loads, the first encode raises
# "Library cublas64_12.dll is not found", and the next encode in the same process never returns.


@pytest.fixture
def whisper(monkeypatch):
    """The real adapter on a fake faster_whisper; ``devices`` records every model it builds."""
    from types import SimpleNamespace

    from frameflow.media.extraction.backends import faster_whisper as module

    state = SimpleNamespace(
        module=module, devices=[], cpu_threads=[], cuda_error=None, cuda_cues_before_error=0, cuda_devices=1
    )

    class WhisperModel:
        def __init__(self, path, *, device, compute_type, local_files_only, cpu_threads=0):
            state.devices.append((device, compute_type))
            state.cpu_threads.append(cpu_threads)
            self.device = device

        def transcribe(self, audio, **kwargs):
            def segments():
                if self.device == "cuda" and state.cuda_error is not None:
                    for _ in range(state.cuda_cues_before_error):
                        yield SimpleNamespace(start=0.0, end=0.5, text="gpu", avg_logprob=0.0)
                    raise state.cuda_error
                yield SimpleNamespace(start=0.0, end=1.0, text=self.device, avg_logprob=0.0)

            return segments(), SimpleNamespace(duration=1.0)

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=WhisperModel))
    monkeypatch.setitem(
        sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=lambda: state.cuda_devices)
    )
    monkeypatch.setattr(module, "_gpu_failed", False)
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(
        gpu_runtime, "find_cuda_libraries", lambda: gpu_runtime.CudaLibraries(True, "GPU pack: C:/pack")
    )
    return state


def _load_whisper():
    from frameflow.media.models.catalog import MODEL_CATALOG

    spec = next(s for s in MODEL_CATALOG if s.backend == "faster-whisper")
    return default_backend_registry().load_asr(spec, Path("/m"))


def _silence(tmp_path):
    import wave

    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000)
    return path


def _transcribe(backend, wav):
    from frameflow.jobs.handlers import CancelToken

    return backend.transcribe(wav, language="zh", cancel=CancelToken(), progress=lambda f: None)


def test_whisper_uses_a_newly_installed_gpu_pack_without_restarting(whisper, monkeypatch, caplog):
    from frameflow.media import compute, gpu_runtime, local_resources

    evicted = []
    has_pack = False

    def find_cublas():
        if has_pack:
            return gpu_runtime.CudaLibraries(True, "GPU pack: C:/pack")
        return gpu_runtime.CudaLibraries(False, None, "cublas64_12.dll not found; install the NVIDIA GPU pack")

    monkeypatch.setattr(whisper.module.sys, "platform", "win32")
    monkeypatch.setattr(gpu_runtime, "find_cuda_libraries", find_cublas)
    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: True)
    monkeypatch.setattr(local_resources, "unload_for_accelerator", lambda: evicted.append(True))
    with caplog.at_level("INFO"), compute.task_compute_scope(isolated=True) as task:
        backend, warnings = _load_whisper()
        assert not task.claims
    assert "ASR: CPU (cublas64_12.dll not found; install the NVIDIA GPU pack)" in caplog.text
    assert whisper.devices == [("cpu", "int8")]
    assert (backend.used.device, warnings) == ("cpu", [])
    assert not evicted and not whisper.module._gpu_failed

    has_pack = True
    with compute.task_compute_scope(isolated=True):
        backend, warnings = _load_whisper()
    assert (backend.used.device, warnings) == ("cuda", [])
    assert evicted == [True]


def test_whisper_keeps_using_a_gpu_that_works(whisper, monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(whisper.module.sys, "platform", "win32")
    with caplog.at_level("INFO"):
        backend, warnings = _load_whisper()
    assert "ASR: cuda (cuBLAS from GPU pack: C:/pack)" in caplog.text
    assert [c.text for c in _transcribe(backend, _silence(tmp_path))] == ["cuda"]
    assert (whisper.devices, backend.used.device, warnings) == ([("cuda", "float16")], "cuda", [])


def test_whisper_restarts_on_the_cpu_when_the_gpu_fails_while_transcribing(whisper, tmp_path):
    whisper.cuda_error = RuntimeError("CUDA failed with error out of memory")
    whisper.cuda_cues_before_error = 1
    backend, _ = _load_whisper()
    assert [c.text for c in _transcribe(backend, _silence(tmp_path))] == ["cpu"]  # no GPU leftovers
    assert backend.used.device == "cpu"
    assert _load_whisper()[0].used.device == "cuda"  # full memory does not rule the GPU out


def test_whisper_never_returns_to_a_gpu_that_failed(whisper, tmp_path):
    whisper.cuda_error = RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
    backend, _ = _load_whisper()
    _transcribe(backend, _silence(tmp_path))
    whisper.devices.clear()
    backend, warnings = _load_whisper()  # the retry that used to hang
    assert whisper.devices == [("cpu", "int8")]
    # Straight to the CPU: no GPU probe, no claim, no Ollama eviction, so no fallback warning.
    assert (backend.used.device, warnings) == ("cpu", [])


def test_whisper_failure_on_the_cpu_is_not_retried(whisper, monkeypatch, tmp_path):
    monkeypatch.setattr(whisper.module, "_gpu_failed", True)
    backend, _ = _load_whisper()
    whisper.devices.clear()

    def broken(*args, **kwargs):
        raise RuntimeError("bad model")

    backend._model.transcribe = broken
    with pytest.raises(RuntimeError, match="bad model"):
        _transcribe(backend, _silence(tmp_path))
    assert whisper.devices == []


def test_whisper_without_a_cuda_runtime_never_claims_the_gpu(whisper, monkeypatch):
    """macOS: CTranslate2 has no CUDA. A claim there took the single inference slot and asked
    Ollama to unload its model for nothing, and ``device="cuda"`` failed with a ValueError."""
    from frameflow.media import compute, local_resources

    whisper.cuda_devices = 0
    monkeypatch.setattr(whisper.module.sys, "platform", "darwin")
    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: True)
    evicted = []
    monkeypatch.setattr(local_resources, "unload_for_accelerator", lambda: evicted.append(1))
    with compute.task_compute_scope(isolated=True):
        backend, warnings = _load_whisper()
        assert compute._inference.acquire(blocking=False)  # the slot stayed free
        compute._inference.release()
    assert (whisper.devices, backend.used.device, warnings, evicted) == ([("cpu", "int8")], "cpu", [], [])


def test_whisper_returns_the_gpu_claim_when_the_gpu_model_fails_to_load(whisper, monkeypatch):
    from frameflow.media import compute, local_resources

    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: True)
    monkeypatch.setattr(local_resources, "unload_for_accelerator", lambda: None)
    real = sys.modules["faster_whisper"].WhisperModel

    def model(path, *, device, **kwargs):
        if device == "cuda":
            raise ValueError("This CTranslate2 package was not compiled with CUDA support")
        return real(path, device=device, **kwargs)

    monkeypatch.setattr(sys.modules["faster_whisper"], "WhisperModel", model)
    with compute.task_compute_scope(isolated=True):
        backend, warnings = _load_whisper()
        assert (backend.used.device, warnings) == ("cpu", ["cuda_fallback_cpu"])
        assert compute._inference.acquire(blocking=False)  # released before the job ends
        compute._inference.release()


def test_whisper_cpu_threads_follow_the_job_share(whisper, monkeypatch):
    from frameflow.media import compute

    monkeypatch.setattr("frameflow.jobs.priority.physical_cores", lambda: 8)
    whisper.cuda_devices = 0
    with compute.task_compute_scope(isolated=True, cpu_threads=2):
        _load_whisper()
    _load_whisper()  # outside a worker job: the whole processor
    assert whisper.cpu_threads == [2, 8]


def test_backend_start_failure_logs_the_reason(whisper, monkeypatch, caplog):
    def broken(path, **kwargs):
        raise ValueError("model.bin is truncated")

    monkeypatch.setattr(sys.modules["faster_whisper"], "WhisperModel", broken)
    whisper.cuda_devices = 0
    with pytest.raises(BackendUnavailable):
        _load_whisper()
    assert "ValueError: model.bin is truncated" in caplog.text


def test_whisper_after_a_gpu_failure_skips_the_cuda_probe_and_the_claim(whisper, monkeypatch):
    from types import SimpleNamespace

    from frameflow.media import compute, local_resources

    probes = []
    monkeypatch.setitem(
        sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=lambda: probes.append(1) or 1)
    )
    monkeypatch.setattr(whisper.module, "_gpu_failed", True)
    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: True)
    evicted = []
    monkeypatch.setattr(local_resources, "unload_for_accelerator", lambda: evicted.append(1))
    with compute.task_compute_scope(isolated=True):
        backend, _ = _load_whisper()
        assert compute._inference.acquire(blocking=False)
        compute._inference.release()
    assert (probes, evicted, backend.used.device) == ([], [], "cpu")


def test_a_failed_backend_returns_only_its_own_share_of_a_job_claim(monkeypatch):
    from frameflow.media import compute

    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: True)
    monkeypatch.setattr("frameflow.media.local_resources.unload_for_accelerator", lambda: None)
    with compute.task_compute_scope(isolated=True):
        assert compute.choose_accelerator("cuda") == "cuda"  # e.g. OCR
        assert compute.choose_accelerator("cuda") == "cuda"  # e.g. Whisper, same claim
        compute.prefer_cpu("cuda")  # Whisper failed on the GPU
        assert not compute._inference.acquire(blocking=False)  # OCR still holds the device
        assert compute.choose_accelerator("cuda") == "cpu"
        compute.release_accelerator("cuda")
        assert compute._inference.acquire(blocking=False)
        compute._inference.release()
    assert compute._inference.acquire(blocking=False)
    compute._inference.release()


def test_full_gpu_memory_while_building_the_model_does_not_rule_the_gpu_out(whisper, monkeypatch):
    real = sys.modules["faster_whisper"].WhisperModel

    def model(path, *, device, **kwargs):
        if device == "cuda":
            raise RuntimeError("CUDA failed with error out of memory")
        return real(path, device=device, **kwargs)

    monkeypatch.setattr(sys.modules["faster_whisper"], "WhisperModel", model)
    backend, _ = _load_whisper()
    assert backend.used.device == "cpu" and not whisper.module._gpu_failed


def test_a_later_out_of_memory_does_not_clear_another_jobs_gpu_failure(whisper, tmp_path):
    # One job's model build failed for good; another job, already on the GPU, then runs out of
    # GPU memory while transcribing. The permanent failure must stay.
    whisper.cuda_error = RuntimeError("CUDA failed with error out of memory")
    backend, _ = _load_whisper()
    assert backend.used.device == "cuda"
    whisper.module._gpu_failed = True  # set by the other job's failed build
    assert [c.text for c in _transcribe(backend, _silence(tmp_path))] == ["cpu"]
    assert whisper.module._gpu_failed is True


def test_speech_model_load_waits_are_cancellable_and_bounded(monkeypatch):
    from frameflow.jobs.handlers import CancelToken, JobCancelled
    from frameflow.media import compute
    from frameflow.media.extraction import backends

    held = [backends._ASR_LOADS.acquire(blocking=False) for _ in range(backends.ASR_LOAD_SLOTS)]
    assert all(held)
    try:
        token = CancelToken()
        token.cancel()
        with compute.task_compute_scope(isolated=True, cancel=token) as task:
            with pytest.raises(JobCancelled), backends.asr_load_slot():
                pass
            assert task.models_loading == 0 and not task.models_loaded
        monkeypatch.setattr(backends, "ASR_LOAD_WAIT_S", 0.3)
        with compute.task_compute_scope(isolated=True, cancel=CancelToken()) as task:
            with backends.asr_load_slot():  # a hung load does not hold the others forever
                assert task.models_loading == 1
            assert task.models_loaded
    finally:
        for _ in held:
            backends._ASR_LOADS.release()


@pytest.mark.parametrize(
    "parallel,threads,workers,intra_threads",
    [(True, 1, 1, 1), (True, 2, 2, 1), (True, 3, 2, 1), (True, 8, 2, 4), (False, 8, 1, 8)],
)
def test_rapidocr_sessions_use_the_job_thread_share(
    monkeypatch, tmp_path, parallel, threads, workers, intra_threads
):
    from types import SimpleNamespace

    from frameflow.media import compute

    seen = {}

    class RapidOCR:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self.text_det = SimpleNamespace(infer=SimpleNamespace(use_cuda=False, use_directml=False))

    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(get_available_providers=lambda: ["CPUExecutionProvider"]))
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", SimpleNamespace(RapidOCR=RapidOCR))
    monkeypatch.setattr("frameflow.jobs.priority.physical_cores", lambda: 8)
    spec = SimpleNamespace(
        files=[SimpleNamespace(rel_path="det.onnx"), SimpleNamespace(rel_path="rec.onnx")],
        area="ocr", backend="rapidocr", model_id="m", version="1",
    )
    from frameflow.media.extraction.backends import default_backend_registry

    with compute.task_compute_scope(isolated=True, cpu_threads=threads):
        registry = default_backend_registry()
        backend = registry.load_ocr(spec, tmp_path, parallel=True) if parallel else registry.load_ocr(spec, tmp_path)
    assert (seen["intra_op_num_threads"], seen["inter_op_num_threads"]) == (intra_threads, 1)
    assert backend.parallel_workers == workers
    assert backend.used.device == "cpu"


def test_parallel_rapidocr_calls_isolate_shape_specific_engine_state(rapidocr, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from types import SimpleNamespace

    from frameflow.media import compute

    overlap = Barrier(2, timeout=3)
    built = []

    class StatefulEngine:
        def __init__(self, **kwargs):
            built.append(self)

        def __call__(self, image):
            self.input_shape = image.shape
            overlap.wait()
            assert self.input_shape == image.shape
            return self.input_shape

    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", SimpleNamespace(RapidOCR=StatefulEngine))
    with compute.task_compute_scope(isolated=True, cpu_threads=2):
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir, device="cpu", parallel=True)
        assert len(built) == 1
        with ThreadPoolExecutor(max_workers=2) as pool:
            images = [np.zeros(shape, dtype=np.uint8) for shape in ((120, 640), (1080, 480))]
            assert list(pool.map(backend._run_engine, images)) == [image.shape for image in images]
    assert len(built) == 2


def test_all_subtitle_bands_include_simultaneous_caption_and_side_label():
    from frameflow.domain.types import NormalizedRect

    backend = object.__new__(RapidOcrBackend)
    boxes = [
        _ocr_box(40, 300, 160, 20, "Name card", .9),
        _ocr_box(250, 300, 500, 20, "Dialogue here", .95),
        _ocr_box(20, 50, 150, 20, "Poster", .85),
        _ocr_box(20, 100, 100, 20, "low", .3),
    ]
    backend._engine = lambda image: (boxes, None)
    bands = backend.recognize_all_subtitles(
        np.zeros((500, 800), dtype=np.uint8),
        NormalizedRect(x=0.0, y=.7, width=1.0, height=.3),
    )
    assert {b.text for b in bands} == {"Name card", "Dialogue here", "Poster"}
    assert all(b.rect.width > 0 and b.glyph_height > 0 for b in bands)


@pytest.fixture
def rapidocr(monkeypatch, tmp_path):
    """A fake RapidOCR whose sessions report the provider ONNX Runtime would put first."""
    from types import SimpleNamespace

    from frameflow.media import compute, gpu_runtime
    from frameflow.media.extraction.backends import rapidocr as module

    state = SimpleNamespace(
        module=module, providers=["CPUExecutionProvider"], builds=[], fail_build_on=set(),
        fail_run_on=set(), session_falls_back=False, rec_falls_back=False, runs=[], guard=True,
    )
    inflight = tmp_path / gpu_runtime.DML_INFLIGHT

    class RapidOCR:
        def __init__(self, **kwargs):
            device = "dml" if kwargs["det_use_dml"] else "cuda" if kwargs["det_use_cuda"] else "cpu"
            assert not state.guard or inflight.exists() == (device == "dml")
            state.builds.append((device, kwargs["intra_op_num_threads"], kwargs["inter_op_num_threads"]))
            if device in state.fail_build_on:
                raise RuntimeError("D3D12 device could not be created")
            first = "CPUExecutionProvider" if device == "cpu" or state.session_falls_back else {
                "dml": "DmlExecutionProvider", "cuda": "CUDAExecutionProvider"}[device]
            session = SimpleNamespace(get_providers=lambda: [first, "CPUExecutionProvider"])
            self.text_det = SimpleNamespace(infer=SimpleNamespace(session=session))
            rec_session = SimpleNamespace(
                get_providers=lambda: ["CPUExecutionProvider" if state.rec_falls_back else first]
            )
            self.text_rec = SimpleNamespace(session=SimpleNamespace(session=rec_session))
            self.device = device

        def __call__(self, image):
            assert not state.guard or inflight.exists() == (self.device == "dml")
            state.runs.append(self.device)
            if self.device in state.fail_run_on:
                raise RuntimeError("DirectML device removed")
            return [[[[0, 0], [10, 0], [10, 5], [0, 5]], "字幕", 0.9]], None

    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(get_available_providers=lambda: state.providers))
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", SimpleNamespace(RapidOCR=RapidOCR))
    monkeypatch.setattr(module, "_gpu_failed", {})
    monkeypatch.setattr(gpu_runtime, "_app_root", lambda: tmp_path)
    monkeypatch.setattr(gpu_runtime, "_dml_checked", False)
    monkeypatch.setattr(gpu_runtime, "_dml_previous_failure", None)
    monkeypatch.setattr(gpu_runtime, "_dml_clean", False)
    monkeypatch.setattr(gpu_runtime, "_dml_attempts", 0)
    monkeypatch.setattr(gpu_runtime, "_dml_stopping", False)
    monkeypatch.delenv(gpu_runtime.FORCE_CPU_OCR_ENV, raising=False)
    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: True)
    monkeypatch.setattr(gpu_runtime, "nvidia_gpu_name", lambda: "NVIDIA GeForce RTX 3060, 6 GB")
    monkeypatch.setattr("frameflow.jobs.priority.physical_cores", lambda: 8)
    state.spec = SimpleNamespace(
        files=[SimpleNamespace(rel_path="det.onnx"), SimpleNamespace(rel_path="rec.onnx")],
        backend="rapidocr", model_id="m", version="1",
    )
    state.dir = tmp_path
    return state


def test_rapidocr_uses_directml_on_windows_when_onnxruntime_has_it(rapidocr, monkeypatch, caplog):
    from frameflow.media import compute

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: False)
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    with caplog.at_level("INFO"), compute.task_compute_scope(isolated=True, cpu_threads=3):
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir, parallel=True)
        # DirectML has its own budget: Whisper's single inference slot stays free.
        assert compute._inference.acquire(blocking=False)
        compute._inference.release()
    assert rapidocr.builds == [("dml", 3, 1)]  # the job's CPU thread share still reaches the sessions
    assert backend.used.device == "dml"
    assert backend.parallel_workers == 1
    assert "OCR: DirectML (high-performance adapter)" in caplog.text


def test_rapidocr_respects_the_windows_force_cpu_switch(rapidocr, monkeypatch):
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    monkeypatch.setenv(gpu_runtime.FORCE_CPU_OCR_ENV, "1")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    assert RapidOcrBackend(rapidocr.spec, rapidocr.dir).used.device == "cpu"
    assert [build[0] for build in rapidocr.builds] == ["cpu"]


def test_rapidocr_uses_cpu_after_a_native_directml_crash(rapidocr, monkeypatch):
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    marker = rapidocr.dir / gpu_runtime.DML_INFLIGHT
    marker.write_text("pid 1234")
    (rapidocr.dir / gpu_runtime.DML_STRIKES).write_text("1\n")  # the previous startup found one too
    assert RapidOcrBackend(rapidocr.spec, rapidocr.dir).used.device == "cpu"
    assert not marker.exists()
    assert (rapidocr.dir / gpu_runtime.DML_DISABLED).is_file()


def test_rapidocr_keeps_directml_after_one_unexplained_stop_and_forgets_it_after_a_clean_run(rapidocr, monkeypatch):
    import numpy as np
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    (rapidocr.dir / gpu_runtime.DML_INFLIGHT).write_text("pid 1234")  # a power cut, say
    backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
    assert backend.used.device == "dml"
    assert (rapidocr.dir / gpu_runtime.DML_STRIKES).read_text().strip() == "1"
    backend.recognize(np.zeros((5, 10), dtype=np.uint8))
    assert not (rapidocr.dir / gpu_runtime.DML_STRIKES).exists()  # a clean DirectML call resets it
    assert not (rapidocr.dir / gpu_runtime.DML_INFLIGHT).exists()


def test_rapidocr_releases_failed_directml_sessions_inside_the_crash_guard(rapidocr, monkeypatch):
    import numpy as np
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    rapidocr.fail_run_on = {"dml"}
    backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
    marker = rapidocr.dir / gpu_runtime.DML_INFLIGHT
    seen = []

    class Engine:
        def __call__(self, image):
            raise RuntimeError("DirectML device removed")

        def __del__(self):
            seen.append(marker.exists())

    backend._engine = Engine()
    backend.recognize(np.zeros((5, 10), dtype=np.uint8))
    assert seen == [True] and backend.used.device == "cpu" and not marker.exists()


def test_a_directml_guard_that_cannot_be_written_does_not_block_directml(rapidocr, monkeypatch, caplog):
    import numpy as np
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    rapidocr.guard = False  # no marker can be written in this test
    monkeypatch.setattr(gpu_runtime, "_app_root", lambda: rapidocr.dir / "missing" / "file.txt")
    (rapidocr.dir / "missing").write_text("a file where the folder should be")
    with caplog.at_level("WARNING"):
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
        assert backend.recognize(np.zeros((5, 10), dtype=np.uint8)).text == "字幕"
    assert backend.used.device == "dml" and "dml" not in rapidocr.module._gpu_failed
    assert "crash guard not written" in caplog.text


def test_rapidocr_stays_on_the_cpu_on_windows_without_the_directml_build(rapidocr, monkeypatch, caplog):
    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    with caplog.at_level("INFO"):
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
    assert (rapidocr.builds, backend.used.device) == ([("cpu", 8, 1)], "cpu")
    assert "OCR: CPU (DmlExecutionProvider not available" in caplog.text


def test_rapidocr_on_macos_ignores_gpu_providers(rapidocr, monkeypatch, caplog):
    monkeypatch.setattr(rapidocr.module.sys, "platform", "darwin")
    rapidocr.providers = ["CoreMLExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
    with caplog.at_level("INFO"):
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
    assert (rapidocr.builds, backend.used.device) == ([("cpu", 8, 1)], "cpu")
    assert "OCR: CPU (macOS: OCR runs on the CPU)" in caplog.text


def test_rapidocr_falls_back_to_the_cpu_when_the_directml_session_fails(rapidocr, monkeypatch, caplog):
    from frameflow.media import compute

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    rapidocr.fail_build_on = {"dml"}
    with caplog.at_level("INFO"), compute.task_compute_scope(isolated=True) as task:
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
        assert "dml" not in task.holders  # the DirectML slot went back
    assert [b[0] for b in rapidocr.builds] == ["dml", "cpu"] and backend.used.device == "cpu"
    assert "D3D12 device could not be created" in caplog.text
    # Later videos in this process do not try DirectML again.
    rapidocr.builds.clear()
    assert RapidOcrBackend(rapidocr.spec, rapidocr.dir).used.device == "cpu"
    assert [b[0] for b in rapidocr.builds] == ["cpu"]
    assert all(compute._dml.acquire(blocking=False) for _ in range(compute.DML_SLOTS))
    for _ in range(compute.DML_SLOTS):
        compute._dml.release()


@pytest.mark.parametrize("stage", ["detection", "recognition"])
def test_rapidocr_notices_onnxruntime_silently_putting_the_session_on_the_cpu(rapidocr, monkeypatch, stage):
    from frameflow.media import compute

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    rapidocr.session_falls_back = stage == "detection"
    rapidocr.rec_falls_back = stage == "recognition"
    with compute.task_compute_scope(isolated=True) as task:
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
        assert "dml" not in task.holders
    assert backend.used.device == "cpu" and "dml" in rapidocr.module._gpu_failed
    assert [build[0] for build in rapidocr.builds] == ["dml", "cpu"]


def test_rapidocr_restarts_on_the_cpu_when_directml_fails_while_recognizing(rapidocr, monkeypatch):
    import numpy as np
    from frameflow.media import compute

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    rapidocr.fail_run_on = {"dml"}
    with compute.task_compute_scope(isolated=True) as task:
        backend = RapidOcrBackend(rapidocr.spec, rapidocr.dir)
        result = backend.recognize(np.zeros((5, 10), dtype=np.uint8))
        assert "dml" not in task.holders
    assert result.text == "字幕"
    assert rapidocr.runs == ["dml", "cpu"] and backend.used.device == "cpu"


def test_parallel_videos_share_at_most_two_directml_ocr_slots(rapidocr, monkeypatch):
    from contextlib import ExitStack

    from frameflow.media import compute

    monkeypatch.setattr(rapidocr.module.sys, "platform", "win32")
    rapidocr.providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    devices = []
    with ExitStack() as jobs:
        for _ in range(compute.DML_SLOTS + 1):
            jobs.enter_context(compute.task_compute_scope(isolated=True))
            devices.append(RapidOcrBackend(rapidocr.spec, rapidocr.dir).used.device)
    assert devices == ["dml"] * compute.DML_SLOTS + ["cpu"]
