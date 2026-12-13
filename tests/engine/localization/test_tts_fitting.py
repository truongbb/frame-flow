import math
import struct
import subprocess
import wave
from math import ceil

import pytest
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import FittingOptions, VoiceSettings
from frameflow.errors import FrameFlowError
from frameflow.media.localization.audio import FfmpegAudioOps
from frameflow.media.localization.fitting import (
    GAP_GUARD_MS,
    borrow_limit_for,
    fit_key,
    plan_fit,
    raw_tts_key,
)
from frameflow.media.localization.wav import (
    TrackEntry,
    assemble_voice_track,
    is_canonical,
    read_wav_info,
    wav_duration_ms,
    write_fitted,
)
from frameflow.media.tools import FfmpegTools

from localization.fakes import canonical_wav

OPT = FittingOptions(max_speed=1.2, allow_gap_borrow=True, auto_shorten=True)


@pytest.mark.parametrize(
    "raw,next_start,dur,opt,kind,speed,end,overflow",
    [
        (1500, 4000, 60000, OPT, "pad", 1.0, 3000, 0),
        (2400, 4000, 60000, OPT, "speed", 1.2, 3000, 0),
        (2401, 4000, 60000, OPT, "borrow", 1.2, 3001, 0),
        (3500, 4000, 60000, OPT, "overflow", 1.2, 3917, 67),
        (
            2401,
            4000,
            60000,
            OPT.model_copy(update={"allow_gap_borrow": False}),
            "overflow",
            1.2,
            3001,
            1,
        ),
        (2401, 3100, 60000, OPT, "overflow", 1.2, 3001, 1),
        (2401, None, 3500, OPT, "borrow", 1.2, 3001, 0),
    ],
)
def test_plan_fit_order(raw, next_start, dur, opt, kind, speed, end, overflow):
    p = plan_fit(
        raw_ms=raw,
        start_ms=1000,
        end_ms=3000,
        borrow_limit_ms=borrow_limit_for(3000, next_start, dur),
        options=opt,
    )
    assert (p.kind, round(p.speed, 6), p.voice_end_ms, p.overflow_ms) == (
        kind,
        speed,
        end,
        overflow,
    )


def test_gap_borrow_never_reaches_next_voice():
    for raw in range(100, 6000, 37):
        for next_start in range(3000, 5000, 53):
            p = plan_fit(
                raw_ms=raw,
                start_ms=1000,
                end_ms=3000,
                borrow_limit_ms=borrow_limit_for(3000, next_start, 60000),
                options=OPT,
            )
            if p.kind != "overflow":
                assert p.voice_end_ms <= max(3000, next_start - GAP_GUARD_MS)
                assert p.voice_end_ms < next_start + (0 if next_start > 3000 else 1)
                assert ceil(raw / p.speed) <= p.voice_end_ms - 1000 + 1
            else:
                assert p.overflow_ms > 0


def test_fit_key_changes_with_timing_borrow_limit_and_options_but_not_text():
    base = {
        "raw_sha256": "a" * 64,
        "start_ms": 0,
        "end_ms": 1000,
        "borrow_limit_ms": 2000,
        "options": OPT,
    }
    k = fit_key(**base)
    assert fit_key(**base) == k
    assert fit_key(**{**base, "end_ms": 1100}) != k
    assert fit_key(**{**base, "borrow_limit_ms": 2100}) != k
    assert fit_key(**{**base, "options": OPT.model_copy(update={"max_speed": 1.3})}) != k
    assert fit_key(**{**base, "raw_sha256": "b" * 64}) != k
    no_borrow = OPT.model_copy(update={"allow_gap_borrow": False})
    assert fit_key(**{**base, "options": no_borrow}) == fit_key(
        **{**base, "options": no_borrow, "borrow_limit_ms": 9}
    )


def test_raw_key_ignores_timing_and_changes_with_voice_text_model():
    cfg = ProviderConfig(
        provider_id="tts-test",
        role="tts",
        adapter="fake_tts",
        model=None,
        updated_at="2026-12-11T08:00:00.000Z",
    )
    voice = VoiceSettings(provider="tts-test", voice_id="vi-test-1")
    k = raw_tts_key(text="xin chào", config=cfg, voice=voice)
    assert (
        raw_tts_key(
            text="xin chào",
            config=cfg.model_copy(update={"updated_at": "2026-12-12T08:00:00.000Z"}),
            voice=voice,
        )
        == k
    )
    assert raw_tts_key(text="chào", config=cfg, voice=voice) != k
    assert (
        raw_tts_key(
            text="xin chào", config=cfg, voice=voice.model_copy(update={"voice_id": "vi-test-2"})
        )
        != k
    )
    assert (
        raw_tts_key(text="xin chào", config=cfg.model_copy(update={"model": "m2"}), voice=voice)
        != k
    )


def tone_wav(path, *, ms, value):
    path.write_bytes(canonical_wav(ms, value))
    return path


def read_samples(path):
    with wave.open(str(path), "rb") as w:
        data = w.readframes(w.getnframes())
    return list(struct.unpack(f"<{len(data) // 2}h", data))


def test_write_fitted_pads_to_exact_length(tmp_path):
    src = tone_wav(tmp_path / "s.wav", ms=1000, value=500)
    write_fitted(src, tmp_path / "d.wav", target_ms=1500)
    info = read_wav_info(tmp_path / "d.wav")
    assert info.frames == 72000 and is_canonical(info) and wav_duration_ms(info) == 1500
    samples = read_samples(tmp_path / "d.wav")
    assert set(samples[:48000]) == {500} and set(samples[48000:]) == {0}


def test_write_fitted_refuses_to_trim_more_than_20ms(tmp_path):
    src = tone_wav(tmp_path / "s.wav", ms=1030, value=1)
    with pytest.raises(ValueError):
        write_fitted(src, tmp_path / "d.wav", target_ms=1000)
    write_fitted(tone_wav(tmp_path / "t.wav", ms=1015, value=1), tmp_path / "e.wav", target_ms=1000)
    assert read_wav_info(tmp_path / "e.wav").frames == 48000


def test_assembled_track_places_each_voice_at_its_start_without_overlap(tmp_path):
    a = tone_wav(tmp_path / "a.wav", ms=1200, value=1000)
    b = tone_wav(tmp_path / "b.wav", ms=500, value=2000)
    assemble_voice_track(
        [TrackEntry(1000, a), TrackEntry(4000, b)], duration_ms=6000, dst=tmp_path / "t.wav"
    )
    frames = read_samples(tmp_path / "t.wav")
    assert len(frames) == 6000 * 48
    assert set(frames[:48000]) == {0} and set(frames[48000 : 48000 + 1200 * 48]) == {1000}
    assert set(frames[2200 * 48 : 4000 * 48]) == {0} and set(frames[4000 * 48 : 4500 * 48]) == {
        2000
    }


def test_assembly_rejects_overlap_and_out_of_bounds(tmp_path):
    a = tone_wav(tmp_path / "a.wav", ms=1200, value=1)
    with pytest.raises(ValueError):
        assemble_voice_track(
            [TrackEntry(0, a), TrackEntry(1000, a)], duration_ms=6000, dst=tmp_path / "t.wav"
        )
    with pytest.raises(ValueError):
        assemble_voice_track([TrackEntry(5000, a)], duration_ms=6000, dst=tmp_path / "t.wav")


def test_non_canonical_wav_detected(tmp_path):
    p = tmp_path / "x.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\x00" * 400)
    assert not is_canonical(read_wav_info(p))
    (tmp_path / "g.wav").write_bytes(b"garbage")
    with pytest.raises(ValueError):
        read_wav_info(tmp_path / "g.wav")


@pytest.mark.requires_ffmpeg
def test_ffmpeg_time_stretch_hits_expected_length(tmp_path, ffmpeg_tools):
    src = tmp_path / "tone.wav"
    with wave.open(str(src), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 48000)))
                for i in range(2400 * 48)
            )
        )
    ops = FfmpegAudioOps(ffmpeg_tools)

    def run(argv):
        return subprocess.run(argv, capture_output=True, check=False)

    ops.time_stretch(src, tmp_path / "fast.wav", 1.2, run=run)
    info = read_wav_info(tmp_path / "fast.wav")
    assert is_canonical(info) and abs(wav_duration_ms(info) - 2000) <= 20
    ops.normalize(src, tmp_path / "n.wav", run=run)
    assert is_canonical(read_wav_info(tmp_path / "n.wav"))


def test_missing_ffmpeg_raises_ffmpeg_unavailable(tmp_path):
    def fail_if_called(argv):
        raise AssertionError("must not run")

    with pytest.raises(FrameFlowError) as e:
        FfmpegAudioOps(FfmpegTools(ffmpeg=None, ffprobe=None)).time_stretch(
            tmp_path / "a.wav", tmp_path / "b.wav", 1.1, run=fail_if_called
        )
    assert e.value.code == "FFMPEG_UNAVAILABLE" and e.value.status_code == 503
