from pathlib import Path

import pytest

from frameflow.jobs.handlers import CancelToken
from frameflow.media.extraction.backends import AsrCue
from frameflow.media.extraction.cues import Cue
from frameflow.services.recap.language import detect_source_language
from frameflow.services.recap.understanding import analyze_cues, recognize_asr


@pytest.mark.parametrize("language,text", [
    ("ja", "こんにちは"), ("ko", "안녕하세요"), ("zh", "你好"), ("vi", "Xin chào"),
])
def test_language_forwarding(language, text):
    calls = []

    class Backend:
        def transcribe(self, path, *, language, cancel, progress):
            calls.append(language)
            return [AsrCue(0, 1000, text, 0.9)]

    assert detect_source_language(text) == language
    cues, detected = recognize_asr(
        Backend(), Path("in.wav"), language=None, cancel=CancelToken(), duration_ms=1000,
    )
    assert calls == [None, language]
    assert detected == language
    assert cues == [Cue(0, 1000, text, 0.9)]


def test_no_audio_without_ocr_needs_review():
    result = analyze_cues("in.mp4", [])
    assert result.status == "needs_review"
    assert result.transcript == []
    assert result.error_code == "recap_no_transcript"


@pytest.mark.parametrize("confidence,status", [(0.9, "complete"), (0.2, "needs_review")])
def test_ocr_only_object_cue(confidence, status):
    cue = Cue(0, 1000, "Xin chào", confidence)
    result = analyze_cues("in.mp4", [cue], frames=[(0, bytes(32))], duration_ms=1000)
    assert result.language == "vi"
    assert result.transcript == [cue]
    assert result.status == status

def test_optional_multimodal_is_noop_without_media_capability():
    from frameflow.services.recap.understanding import optional_multimodal
    assert optional_multimodal(object(), "connection", [(0, b"frame")]) is None

def test_optional_multimodal_no_connection_noop():
    from frameflow.services.recap.understanding import optional_multimodal
    assert optional_multimodal(object(), None, [(0, b"frame")]) is None
