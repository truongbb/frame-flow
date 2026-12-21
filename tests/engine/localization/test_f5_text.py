"""The Vietnamese checkpoint was trained with lowercase, composed text."""

import sys
import unicodedata
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import VoiceSettings
from frameflow.media.localization.fitting import raw_tts_key
from frameflow.media.tts_local import identity
from frameflow.media.tts_local.engine import F5Engine


def test_vietnamese_reference_and_target_use_the_training_text_form(tmp_path, monkeypatch):
    calls = []
    audio = np.zeros((72000, 1), dtype=np.float32)
    monkeypatch.setitem(
        sys.modules,
        "soundfile",
        SimpleNamespace(read=lambda *args, **kwargs: (audio, 24000)),
    )

    def infer(reference, reference_text, targets, *args, **kwargs):
        calls.append((reference_text, targets))
        yield np.ones(24000, dtype=np.float32), 24000, None

    torch = SimpleNamespace(
        from_numpy=lambda array: array,
        manual_seed=lambda seed: None,
        inference_mode=nullcontext,
    )
    engine = F5Engine(None, None, "cpu", torch, infer)
    # macOS input can be decomposed; uppercase Đ/À caused incorrect first words
    # in real inference even after reference and duration were corrected.
    transcript = unicodedata.normalize("NFD", "  Chỗ khoai nưa này đã gọt vỏ.  ")
    target = unicodedata.normalize("NFD", "Đang cho gà con ăn")
    reference = engine.load_reference(tmp_path / "reference.wav", transcript)
    engine.infer_chunk(target, reference, speed=1.0)

    assert calls == [("chỗ khoai nưa này đã gọt vỏ. ", ["đang cho gà con ăn"])]
    # Displayed subtitles and the supplied transcript are not rewritten.
    assert target.startswith("Đ")
    assert transcript.startswith("  C")


def test_normalized_recipe_does_not_reuse_verbatim_audio_cache(monkeypatch):
    config = ProviderConfig(
        provider_id="f5",
        role="tts",
        adapter="f5_local",
        model=None,
        updated_at="2026-12-17T00:00:00.000Z",
    )
    voice = VoiceSettings()
    corrected = raw_tts_key(text="Đang cho gà con ăn", config=config, voice=voice)
    monkeypatch.setattr(identity, "RECIPE_VERSION", 1)
    previous = raw_tts_key(text="Đang cho gà con ăn", config=config, voice=voice)
    assert corrected != previous
