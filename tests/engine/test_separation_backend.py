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
