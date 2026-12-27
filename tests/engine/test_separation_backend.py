"""The torchaudio HDemucs adapter, exercised with stand-in torch modules (no download)."""

import sys
import types

from frameflow.media.models.catalog import ModelFile, ModelSpec
from frameflow.media.separation.backends import TorchaudioHDemucsBackend


def test_hdemucs_builds_architecture_and_loads_only_the_pinned_weights(monkeypatch, tmp_path):
    calls = []

    class Model:
        def load_state_dict(self, state):
            calls.append(("load_state_dict", state))

        def to(self, device):
            calls.append(("to", device))
            return self

        def eval(self):
            return self

    def hdemucs_high(*, sources):
        calls.append(("hdemucs_high", tuple(sources)))
        return Model()

    def load(path, *, map_location, weights_only):
        calls.append(("torch.load", path, weights_only))
        return {"w": 1}

    torch = types.ModuleType("torch")
    torch.load = load
    torch.cuda = types.SimpleNamespace(is_available=lambda: False)
    torch.get_num_threads = lambda: 1
    torchaudio = types.ModuleType("torchaudio")
    models = types.ModuleType("torchaudio.models")
    models.hdemucs_high = hdemucs_high
    pipelines = types.ModuleType("torchaudio.pipelines")

    class Bundle:
        def get_model(self):  # pragma: no cover - must never be called
            raise AssertionError("bundle get_model() downloads pretrained weights")

    pipelines.HDEMUCS_HIGH_MUSDB_PLUS = Bundle()
    for name, module in {
        "torch": torch,
        "torchaudio": torchaudio,
        "torchaudio.models": models,
        "torchaudio.pipelines": pipelines,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    spec = ModelSpec(
        "sep",
        "separation",
        "torchaudio-hdemucs",
        "1",
        (ModelFile("hdemucs.pt", "https://x.invalid/a", "0" * 64, 1),),
        "MIT",
        True,
    )
    backend = TorchaudioHDemucsBackend(spec, tmp_path, "auto")
    assert calls[0] == ("hdemucs_high", ("drums", "bass", "other", "vocals"))
    assert calls[1] == ("torch.load", str(tmp_path / "hdemucs.pt"), True)
    assert ("load_state_dict", {"w": 1}) in calls and backend.used.device == "cpu"


def test_wav_pcm16_round_trip_without_torchaudio_io(tmp_path):
    import inspect
    import wave

    import numpy as np
    from frameflow.media.separation import backends

    stereo = np.stack([np.linspace(-1, 1, 480, dtype=np.float32), np.zeros(480, np.float32)])
    path = tmp_path / "s.wav"
    backends.write_wav_pcm16(path, stereo, 44100)
    with wave.open(str(path), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (2, 2, 44100, 480)
    audio, rate = backends.read_wav_pcm16(path)
    assert rate == 44100 and audio.shape == (2, 480) and audio.dtype == np.float32
    assert np.abs(audio - stereo).max() < 1e-4
    backends.write_wav_pcm16(tmp_path / "loud.wav", stereo * 4, 44100)  # clipped, not wrapped
    loud, _ = backends.read_wav_pcm16(tmp_path / "loud.wav")
    assert loud.max() <= 1.0 and loud[0, -1] > 0.99 and loud[0, 0] < -0.99
    # torchaudio 2.9+ load/save need TorchCodec, which the runtime does not ship.
    source = inspect.getsource(backends.TorchaudioHDemucsBackend)
    assert "torchaudio.load" not in source and "torchaudio.save" not in source


def test_read_wav_pcm16_rejects_non_16_bit(tmp_path):
    import wave

    import pytest
    from frameflow.media.separation.backends import read_wav_pcm16

    path = tmp_path / "s24.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(48000)
        w.writeframes(b"\0\0\0" * 10)
    with pytest.raises(ValueError):
        read_wav_pcm16(path)
