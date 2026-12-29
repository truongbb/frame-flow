import math

import pytest
from frameflow.errors import ValidationFailed
from frameflow.services.recap.audio_mix import build_mix_spec


def test_mix_preserves_explicit_mute_and_ducking():
    spec = build_mix_spec(
        "item", original_volume=0.8, narration_volume=0.6, muted=True, ducking=True
    )
    assert spec.original_muted is True
    assert spec.original_volume == 0
    assert spec.narration_volume == 0.6
    assert "amix" in spec.ffmpeg_filter()


@pytest.mark.parametrize("value", [-0.01, 1.01, math.nan, math.inf])
def test_mix_rejects_invalid_volume(value):
    with pytest.raises(ValidationFailed):
        build_mix_spec("item", original_volume=value)


def test_mix_ducking_can_be_disabled():
    spec = build_mix_spec("item", ducking=False)
    assert spec.ducking is False
    assert "sidechaincompress" not in spec.ffmpeg_filter()


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("ducking", [True, False])
def test_mix_accepts_two_streams_and_preserves_duration(tmp_path, ducking):
    import subprocess

    from frameflow.media.localization.wav import read_wav_info, wav_duration_ms

    output = tmp_path / "mix.wav"
    graph = build_mix_spec("item", 0.5, 0.6, ducking=ducking).ffmpeg_filter()
    assert ("sidechaincompress" in graph) == ducking
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=430:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=905:duration=1",
            "-filter_complex",
            graph,
            "-map",
            "[aout]",
            "-ar",
            "48000",
            "-ac",
            "1",
            str(output),
        ],
        check=True,
    )
    assert wav_duration_ms(read_wav_info(output)) == 1000


@pytest.mark.requires_ffmpeg
def test_video_without_audio_still_uses_second_input_for_narration(tmp_path):
    import subprocess

    from frameflow.media.localization.wav import read_wav_info, wav_duration_ms

    output = tmp_path / "silent-source.wav"
    graph = build_mix_spec("item").ffmpeg_filter(has_original=False)
    subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=size=16x16:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=905:duration=1",
            "-filter_complex", graph, "-map", "[aout]", "-ar", "48000", "-ac", "1", str(output),
        ],
        check=True,
    )
    assert wav_duration_ms(read_wav_info(output)) == 1000
