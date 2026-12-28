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

    state = SimpleNamespace(module=module, devices=[], cuda_error=None, cuda_cues_before_error=0)

    class WhisperModel:
        def __init__(self, path, *, device, compute_type, local_files_only):
            state.devices.append((device, compute_type))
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
    monkeypatch.setattr(module, "_gpu_failed", False)
    monkeypatch.setattr(module, "_load_windows_library", lambda name: None)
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


def test_whisper_uses_the_cpu_when_windows_lacks_the_cuda_math_library(whisper, monkeypatch):
    asked = []

    def missing(name):
        asked.append(name)
        raise FileNotFoundError(name)

    monkeypatch.setattr(whisper.module.sys, "platform", "win32")
    monkeypatch.setattr(whisper.module, "_load_windows_library", missing)
    backend, warnings = _load_whisper()
    assert asked == ["cublas64_12.dll"]
    assert whisper.devices == [("cpu", "int8")]  # a CUDA model is never even built
    assert (backend.used.device, warnings) == ("cpu", ["cuda_fallback_cpu"])


def test_whisper_keeps_using_a_gpu_that_works(whisper, monkeypatch, tmp_path):
    monkeypatch.setattr(whisper.module.sys, "platform", "win32")
    backend, warnings = _load_whisper()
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
    assert (backend.used.device, warnings) == ("cpu", ["cuda_fallback_cpu"])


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
