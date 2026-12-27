import wave

import numpy as np
import pytest
from extraction_fixtures import FakeAsrBackend, FakeOcrBackend, mode_env
from frameflow.domain.types import NormalizedRect
from frameflow.errors import AsrTimestampsInvalid, ErrorCode
from frameflow.media.audio import wav_info
from frameflow.media.extraction import hybrid
from frameflow.media.extraction.asr import prepare_asr_audio, run_asr, validate_asr_cues
from frameflow.media.extraction.backends import AsrCue, OcrResult
from frameflow.media.extraction.cues import Cue
from frameflow.media.extraction.hybrid import match_hybrid, run_hybrid, text_similarity
from media_fixtures import make_clip
from media_helpers import generate

BOTTOM = NormalizedRect(x=0, y=0.8, width=1, height=0.2)


def samples(path):
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def test_validate_asr_cues_clamps_overlap_drops_empty_and_clips():
    cues, warnings = validate_asr_cues(
        [
            AsrCue(0, 1200, "你好", 0.9),
            AsrCue(1000, 1100, "嗯", 0.9),
            AsrCue(1100, 2000, " ", 0.9),
            AsrCue(1200, 6000, "再见", 0.7),
        ],
        duration_ms=5000,
    )
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [
        (0, 1200, "你好"),
        (1200, 5000, "再见"),
    ]
    assert warnings == ["dropped_overlapping_cue"]


def test_validate_asr_cues_moves_partial_overlap_start():
    cues, _ = validate_asr_cues(
        [AsrCue(0, 1000, "a", None), AsrCue(800, 1500, "b", None)], duration_ms=None
    )
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 1000), (1000, 1500)]


@pytest.mark.parametrize(
    "cue", [AsrCue(1000, 1000, "x", None), AsrCue(-1, 10, "x", None), AsrCue(10, 5, "x", None)]
)
def test_asr_cue_without_valid_timestamps_raises(cue):
    with pytest.raises(AsrTimestampsInvalid):
        validate_asr_cues([cue], duration_ms=5000)


def test_long_cue_flagged_for_review():
    cues, _ = validate_asr_cues([AsrCue(0, 31_000, "长", 0.9)], duration_ms=None)
    assert cues[0].flags == ("long_cue",)


@pytest.mark.requires_ffmpeg
def test_asr_audio_is_mono_16k(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=2.0)
    wav = prepare_asr_audio(mode_env(ffmpeg_tools, clip, tmp_path / "w", mode="asr"))
    info = wav_info(wav)
    assert (wav.name, info.sample_rate, info.channels) == ("asr_input.wav", 16000, 1)
    assert abs(info.frames - 32000) <= 160


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("offset", [2500, -500])
def test_asr_preserves_audio_start_offset_in_source_time(ffmpeg_tools, tmp_path, offset):
    clip = make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=4.0)
    env = mode_env(
        ffmpeg_tools,
        clip,
        tmp_path / "w",
        mode="asr",
        asr_audio_index=0,
        asr_source_start_ms=offset,
    )
    data = samples(prepare_asr_audio(env))
    assert abs(len(data) - 64000) <= 160  # always the source duration
    if offset > 0:
        assert np.abs(data[: int(2.4 * 16000)]).max() == 0  # pre-roll silence
        assert np.abs(data[int(2.6 * 16000) :]).max() > 1000
    else:
        assert np.abs(data[:1600]).max() > 1000  # trimmed, tone from frame zero


@pytest.mark.requires_ffmpeg
def test_asr_uses_vocals_input_when_given(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=2.0)
    vocals = tmp_path / "vocals.wav"
    generate(
        str(ffmpeg_tools.ffmpeg),
        vocals,
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=220:duration=2",
        "-ac",
        "2",
        "-ar",
        "44100",
    )
    from frameflow.domain.render import PinnedArtifact
    from frameflow.domain.types import new_id

    fake = FakeAsrBackend([AsrCue(0, 1000, "你好", 0.9)])
    env = mode_env(
        ffmpeg_tools,
        clip,
        tmp_path / "w",
        mode="asr",
        asr=fake,
        asr_input_path=vocals,
        asr_input="vocals",
        asr_input_kind="vocals",
        asr_input_artifact=PinnedArtifact(artifact_id=new_id(), sha256="d" * 64),
        asr_source_start_ms=777,
    )
    out = run_asr(env)
    assert out.asr_input == "vocals" and out.status == "complete"
    assert fake.inputs == [tmp_path / "w" / "asr_input.wav"]
    info = wav_info(fake.inputs[0])
    assert (info.sample_rate, info.channels) == (16000, 1)
    assert np.abs(samples(fake.inputs[0])[:800]).max() > 1000  # stem used at offset 0


@pytest.mark.requires_ffmpeg
def test_asr_no_audio_stream_is_unsupported(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "v.mp4", audio=None)
    out = run_asr(mode_env(ffmpeg_tools, clip, tmp_path, mode="asr", asr=FakeAsrBackend([])))
    assert (out.status, out.error_code) == ("unsupported", ErrorCode.NO_AUDIO_STREAM)


@pytest.mark.requires_ffmpeg
def test_silent_audio_with_no_cues_is_no_content(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "s.mp4", audio="silence")
    fake = FakeAsrBackend([])
    out = run_asr(
        mode_env(ffmpeg_tools, clip, tmp_path, mode="asr", asr=fake),
        load_warnings=("cuda_fallback_cpu",),
    )
    assert (out.status, out.warnings, out.models) == (
        "no_content",
        ("cuda_fallback_cpu", "no_speech_found"),
        (fake.used,),
    )


@pytest.mark.requires_ffmpeg
def test_switching_to_the_cpu_while_transcribing_is_reported(ffmpeg_tools, tmp_path):
    from dataclasses import replace

    clip = make_clip(ffmpeg_tools, tmp_path / "g.mp4", duration_s=2.0)
    fake = FakeAsrBackend([AsrCue(0, 1000, "你好", 0.9)])
    fake.used = replace(fake.used, device="cuda")

    def fall_back():
        fake.used = replace(fake.used, device="cpu")

    fake.on_transcribe = fall_back
    out = run_asr(mode_env(ffmpeg_tools, clip, tmp_path / "w", mode="asr", asr=fake))
    assert (out.warnings, out.models[0].device) == (("cuda_fallback_cpu",), "cpu")


@pytest.mark.requires_ffmpeg
def test_step_is_named_before_the_first_result(ffmpeg_tools, tmp_path):
    """The first segment can take minutes; the card must not keep saying "Source inspected"."""
    from dataclasses import replace

    clip = make_clip(ffmpeg_tools, tmp_path / "p.mp4", duration_s=2.0)
    seen, at_start = [], []
    fake = FakeAsrBackend([], on_transcribe=lambda: at_start.extend(seen))
    env = mode_env(ffmpeg_tools, clip, tmp_path / "w", mode="asr", asr=fake)
    run_asr(replace(env, progress=lambda f, msg: seen.append((f, msg))))
    assert at_start == [(0.0, "Recognising speech")]


def test_text_similarity():
    assert text_similarity("你好 世界", "你好世界") == 1.0
    assert text_similarity("今天", "明天") == 0.5


def test_hybrid_keeps_asr_text_and_flags_disagreement():
    asr = [Cue(0, 2000, "今天天气很好", 0.9), Cue(2000, 4000, "我们去公园", 0.9)]
    ocr = [Cue(0, 1900, "今天天气很好", 0.95), Cue(1900, 4100, "我们去商店", 0.9)]
    m = match_hybrid(asr, ocr)
    assert [(c.start_ms, c.end_ms, c.text) for c in m.cues] == [
        (0, 2000, "今天天气很好"),
        (2000, 4000, "我们去公园"),
    ]
    assert [c.flags for c in m.cues] == [(), ("hybrid_disagreement",)]
    assert (m.candidates[1].ocr_text, m.candidates[1].agrees) == ("我们去商店", False)
    assert m.unmatched_ocr == ()


def test_hybrid_tie_prefers_earlier_ocr_interval():
    m = match_hybrid(
        [Cue(1000, 2000, "甲", 0.9)], [Cue(1500, 2500, "甲", 0.9), Cue(500, 1500, "乙", 0.9)]
    )
    assert m.candidates[0].ocr_text == "乙" and m.cues[0].flags == ("hybrid_disagreement",)


def test_hybrid_adds_on_screen_lines_nobody_speaks():
    asr = [Cue(0, 1000, "甲", 0.9), Cue(3000, 4000, "丙", 0.9)]
    m = match_hybrid(asr, [Cue(1500, 2500, "乙", 0.9), Cue(5000, 6000, "丁", 0.4)])
    assert [(c.start_ms, c.end_ms, c.text) for c in m.cues] == [
        (0, 1000, "甲"),
        (1500, 2500, "乙"),
        (3000, 4000, "丙"),
        (5000, 6000, "丁"),
    ]
    assert [c.text for c in m.unmatched_ocr] == ["乙", "丁"]
    # One candidate per cue, in the cues' order.
    assert [(c.asr_text, c.ocr_text, c.agrees) for c in m.candidates] == [
        ("甲", None, None),
        ("", "乙", None),
        ("丙", None, None),
        ("", "丁", None),
    ]
    assert all(c.flags == () for c in m.cues)


def test_hybrid_trims_an_on_screen_line_that_touches_speech():
    asr = [Cue(0, 1000, "甲甲", 0.9), Cue(4000, 5000, "丙丙", 0.9)]
    ocr = [Cue(0, 800, "甲甲", 0.9), Cue(800, 4200, "乙乙", 0.9), Cue(4200, 5000, "丙丙", 0.9)]
    m = match_hybrid(asr, ocr)
    assert [(c.start_ms, c.end_ms, c.text) for c in m.cues] == [
        (0, 1000, "甲甲"),
        (1000, 4000, "乙乙"),
        (4000, 5000, "丙丙"),
    ]


def test_hybrid_keeps_a_mostly_unspoken_line_that_touches_only_one_cue():
    m = match_hybrid([Cue(0, 1000, "今天天气很好", 0.9)], [Cue(800, 4200, "乡村日常", 0.9)])
    assert [(c.start_ms, c.end_ms, c.text) for c in m.cues] == [
        (0, 1000, "今天天气很好"),
        (1000, 4200, "乡村日常"),
    ]
    # The title is no reading of the speech beside it, so it does not put that cue up for review.
    assert m.cues[0].flags == () and m.candidates[0].ocr_text is None


def test_hybrid_does_not_repeat_a_misheard_line_that_stays_on_screen():
    m = match_hybrid([Cue(1000, 2000, "我们去工员", 0.9)], [Cue(1000, 6000, "我们去公园", 0.9)])
    assert [c.text for c in m.cues] == ["我们去工员"]
    assert m.cues[0].flags == ("hybrid_disagreement",)
    assert m.candidates[0].ocr_text == "我们去公园"


def test_hybrid_does_not_repeat_a_line_that_is_spoken_in_several_cues():
    words = ["今天天气", "真的很好", "我们一起", "去逛公园"]
    asr = [Cue(i * 1000, (i + 1) * 1000, w, 0.9) for i, w in enumerate(words)]
    m = match_hybrid(asr, [Cue(0, 10_000, "".join(words), 0.9)])
    assert [c.text for c in m.cues] == words and m.unmatched_ocr == ()


def test_hybrid_does_not_repeat_a_line_that_is_part_of_a_longer_spoken_cue():
    spoken = "今天天气真的很好我们一起去逛公园"
    m = match_hybrid([Cue(0, 4000, spoken, 0.9)], [Cue(3000, 9000, "去逛公园", 0.9)])
    assert [c.text for c in m.cues] == [spoken] and m.unmatched_ocr == ()


def test_hybrid_does_not_repeat_a_line_that_speech_already_has():
    asr = [Cue(0, 1000, "今天天气很好", 0.9), Cue(1000, 2000, "我们去公园", 0.9)]
    # Shown longer than it is spoken, and a line that is mostly covered by speech.
    m = match_hybrid(asr, [Cue(0, 900, "今天天气很好", 0.9), Cue(1100, 6000, "我们去公园", 0.9)])
    assert [c.text for c in m.cues] == ["今天天气很好", "我们去公园"]
    m = match_hybrid(
        [Cue(0, 3000, "甲", 0.9)], [Cue(0, 1800, "甲", 0.9), Cue(1800, 3200, "乙", 0.9)]
    )
    assert [c.text for c in m.cues] == ["甲"] and m.unmatched_ocr == ()


def test_hybrid_does_not_repeat_a_short_line_first_sampled_after_it_was_spoken():
    asr = [Cue(0, 400, "你好", 0.9)]
    assert [c.text for c in match_hybrid(asr, [Cue(500, 1500, "你好", 0.9)]).cues] == ["你好"]
    # Another line there, or the same line much later, is its own.
    assert len(match_hybrid(asr, [Cue(500, 1500, "乡村日常", 0.9)]).cues) == 2
    assert len(match_hybrid(asr, [Cue(1500, 2500, "你好", 0.9)]).cues) == 2
    # The speech may split the line, and the sampled line may touch only the last part.
    split = [Cue(0, 200, "你好", 0.9), Cue(200, 400, "朋友", 0.9)]
    for start in (380, 500):
        m = match_hybrid(split, [Cue(start, 1500, "你好朋友", 0.9)])
        assert [c.text for c in m.cues] == ["你好", "朋友"]
    # A sign that shares only a few characters with the speech before it is kept.
    m = match_hybrid([Cue(0, 400, "今天我们去公园玩", 0.9)], [Cue(500, 1500, "公园", 0.9)])
    assert len(m.cues) == 2
    # Slower sampling can miss the line for longer.
    assert len(match_hybrid(asr, [Cue(1500, 2500, "你好", 0.9)], sample_ms=2000).cues) == 1


@pytest.mark.requires_ffmpeg
def test_hybrid_no_audio_is_unsupported_with_ocr_suggestion(ffmpeg_tools, tmp_path):
    ocr = FakeOcrBackend([])
    out = run_hybrid(
        mode_env(
            ffmpeg_tools,
            make_clip(ffmpeg_tools, tmp_path / "v.mp4", audio=None),
            tmp_path,
            mode="hybrid",
            ocr=ocr,
            asr=FakeAsrBackend([]),
            region=BOTTOM,
        )
    )
    assert (out.status, out.error_code, out.warnings) == (
        "unsupported",
        ErrorCode.NO_AUDIO_STREAM,
        ("use_ocr_mode",),
    )
    assert ocr.shapes == []  # OCR not run


@pytest.mark.requires_ffmpeg
def test_hybrid_end_to_end_flags_and_unmatched(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "h.mp4", duration_s=3.0)
    asr = FakeAsrBackend([AsrCue(0, 1000, "你好", 0.9)])
    ocr = FakeOcrBackend(
        [OcrResult("你好", 0.9)] * 2 + [OcrResult("", None)] * 2 + [OcrResult("广告", 0.9)]
    )
    out = run_hybrid(
        mode_env(
            ffmpeg_tools,
            clip,
            tmp_path,
            mode="hybrid",
            sample_fps=2.0,
            ocr=ocr,
            asr=asr,
            region=BOTTOM,
        )
    )
    assert out.status == "complete" and out.models == (asr.used, ocr.used)
    assert [c.text for c in out.cues] == ["你好", "广告"] and out.candidates[0].agrees is True
    assert len(out.candidates) == len(out.cues)
    assert [c.text for c in out.unmatched_ocr] == ["广告"] and "unmatched_ocr_text" in out.warnings


@pytest.mark.requires_ffmpeg
def test_hybrid_without_speech_keeps_the_on_screen_text(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "h.mp4", duration_s=1.0)
    out = run_hybrid(
        mode_env(
            ffmpeg_tools,
            clip,
            tmp_path,
            mode="hybrid",
            sample_fps=2.0,
            ocr=FakeOcrBackend([OcrResult("字", 0.9)]),
            asr=FakeAsrBackend([]),
            region=BOTTOM,
        )
    )
    assert out.status == "complete" and "ocr_text_without_speech" in out.warnings
    assert [c.text for c in out.cues] == [c.text for c in out.unmatched_ocr] == ["字"]


@pytest.mark.requires_ffmpeg
def test_hybrid_with_neither_speech_nor_text_is_no_content(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "h.mp4", duration_s=1.0)
    out = run_hybrid(
        mode_env(
            ffmpeg_tools,
            clip,
            tmp_path,
            mode="hybrid",
            sample_fps=2.0,
            ocr=FakeOcrBackend([OcrResult("", None)]),
            asr=FakeAsrBackend([]),
            region=BOTTOM,
        )
    )
    assert out.status == "no_content" and out.cues == () and "no_speech_found" in out.warnings


def test_hybrid_compares_a_caption_that_stays_on_screen_without_trying_every_run_of_cues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compared = 0
    real = hybrid.text_similarity

    def counting(a: str, b: str) -> float:
        nonlocal compared
        compared += 1
        return real(a, b)

    monkeypatch.setattr(hybrid, "text_similarity", counting)
    speech = [Cue(i * 1000, i * 1000 + 900, f"第{i}句台词内容", 0.9) for i in range(400)]
    match_hybrid(speech, [Cue(0, 400_000, "频道名称水印", 0.9)])
    assert compared < 5_000
