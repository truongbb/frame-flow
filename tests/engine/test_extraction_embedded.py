from dataclasses import replace
from pathlib import Path

import pytest
from extraction_fixtures import extract_input, mode_env
from frameflow.domain.hashing import sha256_file
from frameflow.domain.segment import segment_content_hash
from frameflow.domain.types import new_id
from frameflow.errors import ErrorCode, ValidationFailed
from frameflow.media.extraction.cues import (
    Cue,
    build_segments,
    clean_text,
    confidence_summary,
    normalize_for_compare,
)
from frameflow.media.extraction.document import ExtractionDocument, write_extraction_document
from frameflow.media.extraction.embedded import (
    choose_subtitle_stream,
    merge_overlapping_cues,
    parse_srt,
    run_embedded,
)
from frameflow.media.extraction.inputs import ResolvedExtractInput
from frameflow.media.probe import MediaProbe, SubtitleStreamInfo
from media_fixtures import make_clip

E, S, T = new_id(), new_id(), "2026-12-11T08:00:00.000Z"


def probe_with(*subs: SubtitleStreamInfo) -> MediaProbe:
    return MediaProbe(
        format_names=("matroska",),
        duration_ms=5000,
        video=None,
        audio=(),
        subtitle_stream_count=len(subs),
        subtitle_streams=subs,
    )


def sub(i, kind="text", language=None, codec="subrip"):
    return SubtitleStreamInfo(
        index=i + 1, subtitle_index=i, codec_name=codec, language=language, title=None, kind=kind
    )


def test_normalize_for_compare():
    assert normalize_for_compare(" 你好，\n 世界 ") == "你好,世界"


def test_clean_text_collapses_blank_lines():
    assert clean_text("  a \r\n\r\n\n b \n") == "a\nb"


def test_build_segments_assigns_ordinals_hashes_and_review_flags():
    segs = build_segments(
        [
            Cue(0, 1000, "你好", 0.9),
            Cue(1000, 2000, "世界", 0.4),
            Cue(2000, 2500, "嗯", None, ("hybrid_disagreement",)),
        ],
        extraction_id=E,
        source_video_id=S,
        duration_ms=5000,
        now_iso=T,
    )
    assert [s.ordinal for s in segs] == [0, 1, 2]
    assert [s.review_status for s in segs] == ["untouched", "needs_review", "needs_review"]
    assert all(
        s.translation_status == "pending" and s.voice_enabled and s.translated_text is None
        for s in segs
    )
    assert all(s.user_edited_at is None for s in segs)
    assert segs[0].content_hash == segment_content_hash("你好", None, 0, 1000, True)
    assert [s.source_confidence for s in segs] == [0.9, 0.4, None]


def test_build_segments_clips_to_duration_and_drops_late_cues():
    segs = build_segments(
        [Cue(0, 1000, "a"), Cue(4500, 6000, "b"), Cue(5000, 5500, "c")],
        extraction_id=E,
        source_video_id=S,
        duration_ms=5000,
        now_iso=T,
    )
    assert [(s.start_ms, s.end_ms) for s in segs] == [(0, 1000), (4500, 5000)]


def test_build_segments_rejects_overlaps():
    with pytest.raises(ValidationFailed):
        build_segments(
            [Cue(0, 1000, "a"), Cue(500, 1500, "b")],
            extraction_id=E,
            source_video_id=S,
            duration_ms=None,
            now_iso=T,
        )


def test_confidence_summary():
    assert confidence_summary([Cue(0, 1, "a", 0.9), Cue(1, 2, "b", 0.5), Cue(2, 3, "c")]) == {
        "segment_count": 3,
        "mean": pytest.approx(0.7),
        "min": 0.5,
        "low_confidence_count": 1,
        "threshold": 0.6,
    }
    assert confidence_summary([Cue(0, 1, "a")])["mean"] is None


def test_parse_srt_handles_bom_crlf_tags_and_multiline():
    srt = "﻿1\r\n00:00:01,000 --> 00:00:02,500\r\n<i>你好</i>\r\n{\\an8}世界\r\n\r\n"
    assert parse_srt(srt) == [Cue(1000, 2500, "你好\n世界")]


def test_parse_srt_drops_empty_and_inverted_cues():
    srt = "1\n00:00:01,000 --> 00:00:02,000\n<b></b>\n\n2\n00:00:03,000 --> 00:00:02,000\nx\n\n3\n00:00:04,000 --> 00:00:05,000\nok\n"
    assert parse_srt(srt) == [Cue(4000, 5000, "ok")]


def test_merge_overlapping_cues_joins_text_in_start_order():
    cues, merged = merge_overlapping_cues(
        [Cue(1500, 3000, "乙"), Cue(0, 2000, "甲"), Cue(3000, 4000, "丙")]
    )
    assert merged and cues == [Cue(0, 3000, "甲\n乙"), Cue(3000, 4000, "丙")]
    assert merge_overlapping_cues([Cue(0, 1, "a")]) == ([Cue(0, 1, "a")], False)


def test_choose_subtitle_stream_prefers_chinese_text():
    probe = probe_with(
        sub(0, language="eng"),
        sub(1, kind="image", language="chi", codec="hdmv_pgs_subtitle"),
        sub(2, language="zho"),
    )
    assert choose_subtitle_stream(probe).subtitle_index == 2
    assert choose_subtitle_stream(probe_with(sub(0, language="eng"), sub(1))).subtitle_index == 0
    assert choose_subtitle_stream(probe_with(sub(0, kind="image"))) is None


def test_embedded_image_only_subtitles_unsupported(tmp_path):
    env = mode_env(
        None,
        tmp_path / "x.mkv",
        tmp_path,
        probe=probe_with(sub(0, kind="image", codec="hdmv_pgs_subtitle")),
        ffmpeg=Path("/none"),
    )
    out = run_embedded(env)
    assert (out.status, out.error_code, out.warnings) == (
        "unsupported",
        ErrorCode.IMAGE_SUBTITLES_UNSUPPORTED,
        ("use_ocr_mode",),
    )


def test_embedded_without_subtitle_stream_is_no_content(tmp_path):
    env = mode_env(None, tmp_path / "x.mkv", tmp_path, probe=probe_with(), ffmpeg=Path("/none"))
    out = run_embedded(env)
    assert (out.status, out.cues, out.warnings) == ("no_content", (), ("no_subtitle_stream",))


@pytest.mark.requires_ffmpeg
def test_embedded_text_track_extracted_end_to_end(ffmpeg_tools, tmp_path):
    clip = make_clip(
        ffmpeg_tools,
        tmp_path / "e.mp4",
        duration_s=4.0,
        srt="1\n00:00:00,500 --> 00:00:01,500\n你好\n\n2\n00:00:02,000 --> 00:00:03,000\n再见\n",
    )
    out = run_embedded(mode_env(ffmpeg_tools, clip, tmp_path / "work"))
    assert out.status == "complete"
    assert [(c.start_ms, c.end_ms, c.text) for c in out.cues] == [
        (500, 1500, "你好"),
        (2000, 3000, "再见"),
    ]
    assert all(c.confidence is None for c in out.cues)


def test_extraction_document_written_atomically_and_hashed(tmp_path):
    doc = ExtractionDocument(
        extraction_id=E,
        source_video_id=S,
        source_hash="b" * 64,
        mode="embedded",
        config={},
        models=[],
        asr_input=None,
        segments=[{"ordinal": 0, "text": "你好"}],
        unmatched_ocr=[],
        warnings=[],
        confidence_summary=confidence_summary([]),
    )
    path = tmp_path / "w" / "extraction.json"
    digest = write_extraction_document(doc, path)
    assert digest == sha256_file(path)
    assert ExtractionDocument.model_validate_json(path.read_bytes()) == doc
    assert not list(path.parent.glob("*.tmp"))


def test_resolved_input_hash_is_validated():
    value = extract_input()
    resolved = ResolvedExtractInput.of(value)
    assert ResolvedExtractInput.model_validate(resolved.model_dump()) == resolved
    with pytest.raises(ValueError):
        ResolvedExtractInput(resolved_input=value, resolved_input_hash="0" * 64)


def test_extract_input_rejects_half_set_asr_input():
    from frameflow.domain.render import PinnedArtifact

    with pytest.raises(ValueError):
        extract_input(asr_input_artifact=PinnedArtifact(artifact_id=new_id(), sha256="c" * 64))
    assert replace(Cue(0, 1, "a"), text="b").text == "b"
