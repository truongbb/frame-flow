"""Shortening never escalates a free local voice job to a paid translation call (C1)."""

from __future__ import annotations

import pytest
from frameflow.db.repositories.localization import replace_provider_configs
from frameflow.db.repositories.segments import get_segment
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import FittingOptions
from frameflow.errors import ErrorCode
from frameflow.jobs.service import retry_job
from frameflow.media.localization.voice_deps import check_voice_dependencies
from frameflow.providers.base import ProviderAvailability
from frameflow.providers.errors import ProviderResponseInvalid
from frameflow.providers.registry import AdapterSpec

from localization.conftest import LLM, TTS
from localization.helpers import new_tts_job, provider_rows, set_translations


def _register_local(runtime, adapter, impl):
    caps = impl.capabilities.model_copy(update={"local": True, "requires_key": False})
    runtime.registry.register(
        AdapterSpec(
            adapter=adapter,
            capabilities=caps,
            build=lambda config, secret, timeout: impl,
            availability=lambda config: ProviderAvailability(available=True),
        )
    )


def _rows(db, translation_adapter, tts_adapter):
    with db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                ProviderConfig(
                    provider_id=LLM,
                    role="translation",
                    adapter=translation_adapter,
                    model="m1",
                    updated_at=tx.now_iso,
                ),
                ProviderConfig(
                    provider_id=TTS,
                    role="tts",
                    adapter=tts_adapter,
                    model=None,
                    updated_at=tx.now_iso,
                ),
            ],
        )


@pytest.fixture
def overflowing(app_db, localized_source):
    src, segs = localized_source(
        [(1000, 2000, "一"), (2300, 4000, "二")], fitting=FittingOptions(auto_shorten=True)
    )
    set_translations(app_db, segs, ["a b c d e f g h i j", "k"])
    return src, segs


def test_local_voice_with_paid_translation_reports_overflow_without_any_call(
    app_db,
    configured_providers,
    localization_runtime,
    fake_translator,
    fake_tts,
    overflowing,
    run_job,
):
    _register_local(localization_runtime, "fake_local_tts", fake_tts)
    _rows(app_db, "fake_llm", "fake_local_tts")
    src, segs = overflowing
    fake_translator.script(shorten_text="a b c")
    out = run_job(new_tts_job(app_db, src).id)
    assert out.state == "waiting_review" and out.error_code == "TTS_OVERFLOW"
    assert fake_translator.calls == []  # never a paid shortening call
    assert provider_rows(app_db) == []
    seg = get_segment(app_db.connection(), segs[0].id)
    assert seg.review_status == "needs_review" and seg.translated_text == "a b c d e f g h i j"
    report = check_voice_dependencies(app_db.connection(), src.id)
    assert report.overflow_segment_ids == [segs[0].id]


def test_local_voice_with_local_translation_shortens_locally(
    app_db, localization_runtime, fake_translator, fake_tts, overflowing, run_job
):
    _register_local(localization_runtime, "fake_local_tts", fake_tts)
    _register_local(localization_runtime, "fake_local_llm", fake_translator)
    _rows(app_db, "fake_local_llm", "fake_local_tts")
    src, segs = overflowing
    fake_translator.script(shorten_text="a b c")
    out = run_job(new_tts_job(app_db, src).id)
    assert out.state == "completed", out
    assert [c.request.mode for c in fake_translator.calls] == ["shorten"]
    assert provider_rows(app_db) == []
    seg = get_segment(app_db.connection(), segs[0].id)
    assert seg.translated_text == "a b c" and seg.review_status == "needs_review"


def test_paid_voice_with_local_translation_may_shorten(
    app_db,
    configured_providers,
    localization_runtime,
    fake_translator,
    fake_tts,
    overflowing,
    run_job,
):
    _register_local(localization_runtime, "fake_local_llm", fake_translator)
    _rows(app_db, "fake_local_llm", "fake_tts")
    src, _ = overflowing
    fake_translator.script(shorten_text="a b c")
    out = run_job(new_tts_job(app_db, src).id)
    assert out.state == "completed", out
    assert [r.operation for r in provider_rows(app_db)] == ["tts", "tts", "tts"]


def test_invalid_optional_shortening_keeps_audio_and_continues_other_segments(
    app_db, localization_runtime, fake_translator, fake_tts, overflowing, run_job,
    finish_like_worker,
):
    _register_local(localization_runtime, "fake_local_tts", fake_tts)
    _register_local(localization_runtime, "fake_local_llm", fake_translator)
    _rows(app_db, "fake_local_llm", "fake_local_tts")
    src, segs = overflowing
    fake_translator.script(raise_always=ProviderResponseInvalid(
        ErrorCode.TRANSLATION_RESPONSE_INVALID, reason="not_json"
    ))
    job = new_tts_job(app_db, src)
    out = run_job(job.id)
    assert out.state == "waiting_review" and out.error_code == "TTS_OVERFLOW"
    assert len(fake_tts.calls) == 2
    report = check_voice_dependencies(app_db.connection(), src.id)
    assert report.overflow_segment_ids == [segs[0].id]
    assert segs[1].id in report.voice_artifacts
    finish_like_worker(job.id, out)
    fake_translator.script(shorten_text="a b c")
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert run_job(job.id).state == "completed"
    assert len(fake_tts.calls) == 3  # only the newly shortened first cue is synthesized
