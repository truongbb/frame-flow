"""Vendored ViZipVoice inference subset and ``ViZipEngine`` (no torch needed).

The vendored modules need torch, so these tests read their source, import only the torch-free
``vizip.text`` helpers, and drive ``ViZipEngine`` through its constructor with fakes. The real
model runs only in the opt-in test (``FRAMEFLOW_TEST_VIZIP_DIR``).
"""

from __future__ import annotations

import ast
import contextlib
import inspect
import io
import json
import os
import sys
import types
import wave
from pathlib import Path
from typing import Any

import frameflow
import numpy as np
import pytest
from frameflow.media.models.catalog import MODEL_CATALOG, VIZIP_MODEL_ID
from frameflow.media.tts_local import identity
from frameflow.media.tts_local.vizip.text import (
    cleanup_vietnamese_spacing,
    get_sentence_inference_params,
    normalize_vietnamese_text,
)
from frameflow.media.tts_local.vizip_engine import (
    VINORM_DIR,
    ViZipEngine,
    load_vinorm_normalizer,
    vinorm_files,
)

VENDOR = Path(frameflow.__file__).parent / "media/tts_local/vizip"
PIN = "7c09abc215c775ea0c6377bd018e90aa45bddcc8"
# The files soe-vinorm 0.3.2 opens below ``model_path`` (nsw_detector.py: crf.pkl;
# nsw_expander.py AbbreviationExpander: scorer.onnx + config.json). Everything else it reads
# ships inside the wheel (data/dictionaries).
SOE_VINORM_OPENS = {
    "nsw_detector/crf.pkl",
    "abbreviation_expander/v0.2/scorer.onnx",
    "abbreviation_expander/v0.2/config.json",
}


def imported_modules(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def vizip_spec() -> Any:
    return next(s for s in MODEL_CATALOG if s.model_id == VIZIP_MODEL_ID)


def test_vendored_files_carry_attribution() -> None:
    assert "Apache License" in (VENDOR / "LICENSE").read_text()
    notice = (VENDOR / "NOTICE").read_text()
    assert "ZipVoice" in notice and "ViZipvoice" in notice
    pys = sorted(VENDOR.glob("*.py"))
    assert {p.name for p in pys} == {
        "__init__.py",
        "common.py",
        "feature.py",
        "infer.py",
        "scaling.py",
        "solver.py",
        "text.py",
        "tokenizer.py",
        "zipformer.py",
        "zipvoice.py",
    }
    for py in pys:
        head = py.read_text().splitlines()[0]
        assert head.startswith("# Vendored from https://github.com/iamdinhthuan/ViZipvoice/blob/")
        assert PIN in head and "Apache-2.0" in head and "Modified for FrameFlow:" in head, py


def test_vendored_code_has_no_network_or_unused_stacks() -> None:
    banned = {
        "huggingface_hub",
        "jieba",
        "pypinyin",
        "piper_phonemize",
        "cn2an",
        "inflect",
        "tensorboard",
        "k2",
        "zipvoice",
    }
    for py in VENDOR.glob("*.py"):
        text = py.read_text()
        mods = imported_modules(ast.parse(text))
        assert not {n.split(".")[0] for n in mods} & banned, py
        assert not any("tensorboard" in m or "distributed" in m for m in mods), py
        assert "torchaudio.load" not in text and "torchaudio.save" not in text, py
        assert "from_pretrained" not in text and "hf_hub_download" not in text, py
        # Internal imports point at the vendored package, never at upstream's layout.
        internal = {m for m in mods if m.startswith("frameflow.")}
        assert all(m.startswith("frameflow.media.tts_local.vizip") for m in internal), py


def test_text_helpers_match_upstream() -> None:
    assert cleanup_vietnamese_spacing("Xin chào , bạn !") == "Xin chào, bạn!"
    assert cleanup_vietnamese_spacing("  ( a )  “ b ” ") == "(a) “b”"
    assert get_sentence_inference_params("Chào.", 16, 1.0) == (24, 0.6, 1)
    assert get_sentence_inference_params("Chào.", 32, 1.0) == (32, 0.6, 1)
    assert get_sentence_inference_params("Chào bạn nhé.", 16, 1.0) == (16, 0.8, 3)
    assert get_sentence_inference_params("Hôm nay trời rất đẹp.", 16, 1.0) == (16, 1.0, 5)
    assert get_sentence_inference_params("Hôm nay trời rất đẹp.", 16, 1.3) == (16, 1.3, 5)
    assert normalize_vietnamese_text("a ,b", lambda s: s.upper()) == "A, B"


def test_text_helpers_need_no_torch() -> None:
    mods = imported_modules(ast.parse((VENDOR / "text.py").read_text()))
    assert {m.split(".")[0] for m in mods} <= {"re", "collections", "__future__"}


def test_catalog_pins_every_vinorm_file_soe_vinorm_opens() -> None:
    pinned = {f.rel_path for f in vizip_spec().files}
    assert {f"{VINORM_DIR}/{rel}" for rel in SOE_VINORM_OPENS} <= pinned
    assert set(vinorm_files()) == SOE_VINORM_OPENS


def test_installed_soe_vinorm_opens_only_the_pinned_files() -> None:
    soe = pytest.importorskip("soe_vinorm")
    root = Path(soe.__file__).parent
    detector = (root / "nsw_detector.py").read_text()
    expander = (root / "nsw_expander.py").read_text()
    assert soe.__version__ == "0.3.2"
    assert '"nsw_detector"' in detector and '"crf.pkl"' in detector
    assert '"abbreviation_expander" / "v0.2"' in expander
    assert '"scorer.onnx"' in expander and '"config.json"' in expander


class _Raises:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, *args: object, **kwargs: object) -> str:
        self.calls.append(str(kwargs.get("repo_id") or args))
        raise AssertionError("runtime code must never download")


def _install_fake_hub_and_vinorm(monkeypatch: pytest.MonkeyPatch) -> tuple[_Raises, list[dict]]:
    """A fake ``huggingface_hub`` that raises, and a fake ``soe_vinorm`` that behaves like
    0.3.2: with ``model_path=None`` it calls ``snapshot_download``; otherwise it opens the
    three files below ``model_path``."""
    hub_calls = _Raises()
    hub = types.ModuleType("huggingface_hub")
    hub.hf_hub_download = hub_calls  # type: ignore[attr-defined]
    hub.snapshot_download = hub_calls  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)

    created: list[dict] = []

    class FakeSoeNormalizer:
        def __init__(self, **kwargs: object) -> None:
            created.append(dict(kwargs))
            model_path = kwargs.get("model_path")
            if model_path is None:
                model_path = sys.modules["huggingface_hub"].snapshot_download(
                    repo_id="vinhdq842/soe-vinorm"
                )
            for rel in SOE_VINORM_OPENS:
                (Path(str(model_path)) / rel).read_bytes()

        def normalize(self, text: str) -> str:
            return text.replace("1", " một ")

    soe = types.ModuleType("soe_vinorm")
    soe.SoeNormalizer = FakeSoeNormalizer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "soe_vinorm", soe)
    return hub_calls, created


def _write_vinorm(root: Path) -> Path:
    vinorm = root / VINORM_DIR
    for rel in SOE_VINORM_OPENS:
        (vinorm / rel).parent.mkdir(parents=True, exist_ok=True)
        (vinorm / rel).write_bytes(b"x")
    return vinorm


def test_normalizer_uses_local_vinorm_files_and_never_downloads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub_calls, created = _install_fake_hub_and_vinorm(monkeypatch)
    vinorm = _write_vinorm(tmp_path)

    normalize = load_vinorm_normalizer(vinorm)

    assert created == [{"model_path": str(vinorm)}]
    assert hub_calls.calls == []
    assert normalize("có 1 con") == "có  một  con"


def test_normalizer_refuses_missing_vinorm_file_instead_of_downloading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub_calls, created = _install_fake_hub_and_vinorm(monkeypatch)
    vinorm = _write_vinorm(tmp_path)
    (vinorm / "nsw_detector/crf.pkl").unlink()

    with pytest.raises(FileNotFoundError, match="crf.pkl"):
        load_vinorm_normalizer(vinorm)

    assert created == [] and hub_calls.calls == []


def test_load_sets_hf_offline_only_when_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    (tmp_path / "config.json").write_text(json.dumps({"feature": {"sampling_rate": 24000}}))
    monkeypatch.setitem(sys.modules, "torch", None)  # stop right after the env setup
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    with pytest.raises(ImportError):
        ViZipEngine.load(tmp_path)
    assert os.environ["HF_HUB_OFFLINE"] == "1"

    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    with pytest.raises(ImportError):
        ViZipEngine.load(tmp_path)
    assert os.environ["HF_HUB_OFFLINE"] == "0"


def test_load_rejects_sample_rate_before_importing_or_allocating_models(monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    monkeypatch.setitem(sys.modules, "torch", None)
    (tmp_path / "config.json").write_text(json.dumps({"feature": {"sampling_rate": 22050}}))
    with pytest.raises(ValueError, match="22050 Hz, expected 24000"):
        ViZipEngine.load(tmp_path)


def test_load_reports_an_empty_checkpoint_without_loading_the_vocoder(monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    import frameflow.media.tts_local.vizip_engine as runtime

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    (tmp_path / "config.json").write_text(json.dumps({"feature": {"sampling_rate": 24000}, "model": {}}))
    torch = types.ModuleType("torch")
    torch.load = lambda *args, **kwargs: {"model": {}}
    torch.get_num_threads = lambda: 1
    monkeypatch.setitem(sys.modules, "torch", torch)
    vocoder = MagicMock()
    model = MagicMock()
    imports = {
        "lhotse.utils": {"fix_random_seed": lambda seed: None},
        "frameflow.media.tts_local.vizip.feature": {"VocosFbank": MagicMock()},
        "frameflow.media.tts_local.vizip.infer": {"generate_sentence": MagicMock(), "get_vocoder": vocoder, "load_prompt_wav": MagicMock()},
        "frameflow.media.tts_local.vizip.tokenizer": {"SimpleTokenizer": lambda path: types.SimpleNamespace(vocab_size=2, pad_id=0)},
        "frameflow.media.tts_local.vizip.zipvoice": {"ZipVoice": model},
    }
    for name, members in imports.items():
        module = types.ModuleType(name)
        module.__dict__.update(members)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(runtime, "probe_system_resources", lambda path: types.SimpleNamespace(available_memory_bytes=16 * 1024**3))
    monkeypatch.setattr(runtime, "load_vinorm_normalizer", lambda path: str)
    with pytest.raises(ValueError, match="checkpoint contains no model weights"):
        ViZipEngine.load(tmp_path, device="cpu")
    vocoder.assert_not_called()
    model.return_value.load_state_dict.assert_not_called()


def test_infer_chunk_option_shape_fits_the_clone_loop() -> None:
    params = inspect.signature(ViZipEngine.infer_chunk).parameters
    assert list(params) == ["self", "text", "reference", "speed", "seed"]
    assert params["speed"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["seed"].kind is inspect.Parameter.KEYWORD_ONLY
    load = inspect.signature(ViZipEngine.load).parameters
    assert load["device"].kind is inspect.Parameter.KEYWORD_ONLY


class _FakeTorch:
    def inference_mode(self) -> contextlib.AbstractContextManager[None]:
        return contextlib.nullcontext()


class _FakeTensor:
    def __init__(self, data: np.ndarray) -> None:
        self.data = data

    def cpu(self) -> _FakeTensor:
        return self

    def numpy(self) -> np.ndarray:
        return self.data


def _fake_engine(
    events: list[tuple[str, Any]], audio: np.ndarray | None = None, rate: int = 24000
) -> ViZipEngine:
    def generate(**kwargs: Any) -> _FakeTensor:
        events.append(("generate", kwargs))
        return _FakeTensor(np.full((1, 2400), 0.25, np.float32) if audio is None else audio)

    def load_prompt(path: str, sampling_rate: int) -> str:
        events.append(("load_prompt", (path, sampling_rate)))
        return "PROMPT-WAV"

    return ViZipEngine(
        model="M",
        vocoder="V",
        tokenizer="T",
        feature_extractor="F",
        normalizer=lambda s: s.replace("2", " hai "),
        device="cpu",
        torch=_FakeTorch(),
        generate=generate,
        load_prompt=load_prompt,
        seed_everything=lambda seed: events.append(("seed", seed)),
        sampling_rate=rate,
    )


def test_infer_chunk_seeds_each_chunk_and_applies_sentence_params(tmp_path: Path) -> None:
    events: list[tuple[str, Any]] = []
    engine = _fake_engine(events)
    ref = engine.load_reference(tmp_path / "ref.wav", "Xin chào , có 2 bạn")
    assert events == [("load_prompt", (str(tmp_path / "ref.wav"), 24000))]

    first = engine.infer_chunk("Chào.", ref, speed=1.2, seed=667)
    second = engine.infer_chunk("Hôm nay có 2 người đến chơi.", ref, speed=1.2, seed=667)

    assert [e[0] for e in events[1:]] == ["seed", "generate", "seed", "generate"]
    assert events[1] == ("seed", 667) and events[3] == ("seed", 667)
    one_word, many_words = events[2][1], events[4][1]
    common = {
        "prompt_wav": "PROMPT-WAV",
        "prompt_text": "Xin chào, có hai bạn",
        "model": "M",
        "vocoder": "V",
        "tokenizer": "T",
        "feature_extractor": "F",
        "device": "cpu",
        "guidance_scale": identity.VIZIP_GUIDANCE_SCALE,
        "t_shift": identity.VIZIP_T_SHIFT,
        "target_rms": identity.VIZIP_TARGET_RMS,
        "feat_scale": identity.VIZIP_FEAT_SCALE,
        "sampling_rate": identity.VIZIP_OUTPUT_RATE,
    }
    assert one_word == {**common, "text": "Chào.", "num_step": 24, "speed": 0.6}
    assert many_words == {
        **common,
        "text": "Hôm nay có hai người đến chơi.",
        "num_step": identity.VIZIP_NUM_STEP,
        "speed": 1.2,
    }
    for out in (first, second):
        assert isinstance(out, np.ndarray) and out.dtype == np.float32 and out.shape == (2400,)


@pytest.mark.parametrize(
    "audio",
    [np.zeros((1, 0), np.float32), np.array([[0.1, np.nan]], np.float32)],
    ids=["empty", "non-finite"],
)
def test_infer_chunk_rejects_unusable_audio(audio: np.ndarray, tmp_path: Path) -> None:
    engine = _fake_engine([], audio=audio)
    ref = engine.load_reference(tmp_path / "ref.wav", "Xin chào bạn")
    with pytest.raises(ValueError, match="ViZipVoice returned unusable audio"):
        engine.infer_chunk("Xin chào các bạn thân mến.", ref, speed=1.0, seed=666)


def test_infer_chunk_rejects_text_that_normalizes_to_nothing(tmp_path: Path) -> None:
    engine = _fake_engine([])
    ref = engine.load_reference(tmp_path / "ref.wav", "Xin chào bạn")
    with pytest.raises(ValueError, match="no text"):
        engine.infer_chunk("   ", ref, speed=1.0, seed=666)


def test_engine_rejects_model_with_other_sample_rate() -> None:
    with pytest.raises(ValueError, match="24000"):
        _fake_engine([], rate=22050)


def _decode(data: bytes) -> tuple[int, np.ndarray]:
    with wave.open(io.BytesIO(data)) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        return w.getframerate(), pcm.astype(np.float32) / 32767.0


def test_encode_joins_with_gap_fades_edges_and_peak_limits() -> None:
    engine = _fake_engine([])
    rate = identity.VIZIP_OUTPUT_RATE
    a = np.full(rate // 2, 0.5, np.float32)
    b = np.full(rate // 2, -2.0, np.float32)  # loudest part: limited to PEAK_LIMIT

    out_rate, samples = _decode(engine.encode([a, b]))

    gap = rate * identity.VIZIP_GAP_MS // 1000
    fade_in = rate * identity.VIZIP_FADE_IN_MS // 1000
    fade_out = rate * identity.VIZIP_FADE_OUT_MS // 1000
    scale = identity.PEAK_LIMIT / 2.0
    assert out_rate == rate
    assert samples.size == a.size + gap + b.size
    assert samples[0] == 0.0 and samples[-1] == 0.0
    assert samples[fade_in // 2] == pytest.approx(
        0.5 * scale * (fade_in // 2) / (fade_in - 1), abs=1e-3
    )
    assert samples[fade_in + 10] == pytest.approx(0.5 * scale, abs=1e-3)
    assert np.all(samples[a.size : a.size + gap] == 0.0)
    assert samples[a.size + gap + 10] == pytest.approx(-identity.PEAK_LIMIT, abs=1e-3)
    assert samples[-fade_out // 2] == pytest.approx(
        -identity.PEAK_LIMIT * (fade_out // 2 - 1) / (fade_out - 1), abs=1e-3
    )
    assert float(np.abs(samples).max()) <= identity.PEAK_LIMIT + 1e-4


def test_encode_single_part_has_no_gap_and_rejects_nothing() -> None:
    engine = _fake_engine([])
    part = np.full(4800, 0.1, np.float32)
    _, samples = _decode(engine.encode([part]))
    assert samples.size == part.size
    with pytest.raises(ValueError, match="no audio"):
        engine.encode([])


def test_close_releases_model_and_vocoder() -> None:
    engine = _fake_engine([])
    engine.close()
    assert engine._model is None and engine._vocoder is None and engine._normalizer is None


@pytest.mark.skipif(
    not os.environ.get("FRAMEFLOW_TEST_VIZIP_DIR"), reason="set FRAMEFLOW_TEST_VIZIP_DIR"
)
def test_real_vizip_one_sentence_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # pragma: no cover - opt-in
    # The dir is an installed generation (or an HF snapshot laid out like it) plus
    # reference.wav / reference.txt. Every download entry point raises while loading.
    root = Path(os.environ["FRAMEFLOW_TEST_VIZIP_DIR"])
    import huggingface_hub
    import soe_vinorm.utils

    hub_calls = _Raises()
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", hub_calls)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", hub_calls)
    monkeypatch.setattr(soe_vinorm.utils, "snapshot_download", hub_calls)
    engine = ViZipEngine.load(root, device="cpu")
    ref = engine.load_reference(root / "reference.wav", (root / "reference.txt").read_text())
    data = engine.encode(
        [engine.infer_chunk("Bánh bao to vừa hấp xong.", ref, speed=1.0, seed=666)]
    )
    engine.close()
    assert hub_calls.calls == []
    with wave.open(io.BytesIO(data)) as w:
        assert w.getframerate() == 24000 and w.getnframes() > 0
