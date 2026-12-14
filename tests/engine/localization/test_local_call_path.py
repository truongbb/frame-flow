"""Local call path: fence + currency gate, cancellation, no ledger/spend/key, R3 placeholder."""

from __future__ import annotations

import pytest
from frameflow.db.repositories.localization import (
    get_translation_cache,
    replace_provider_configs,
)
from frameflow.db.repositories.segments import get_segment
from frameflow.db.repositories.sources import get_source_video, set_localization_settings
from frameflow.domain.localization import ProviderConfig
from frameflow.jobs.handlers import JobCancelled
from frameflow.media.localization.voice_deps import check_voice_dependencies
from frameflow.providers.base import ProviderAvailability
from frameflow.providers.registry import AdapterSpec

from localization.conftest import LLM, TTS, localization_settings
from localization.helpers import (
    new_translate_job,
    new_tts_job,
    patch_source_text,
    provider_rows,
    refs,
    set_translations,
)


@pytest.fixture
def local_providers(localization_runtime, fake_translator, fake_tts, app_db, keystore):
    """Keyless local twins of the fakes, stored under the usual test provider IDs."""
    ids = {LLM: "fake_local_llm", TTS: "fake_local_tts"}
    for adapter, impl in (("fake_local_llm", fake_translator), ("fake_local_tts", fake_tts)):
        caps = impl.capabilities.model_copy(update={"local": True, "requires_key": False})
        localization_runtime.registry.register(
            AdapterSpec(
                adapter=adapter,
                capabilities=caps,
                build=lambda config, secret, timeout, impl=impl: impl,
                availability=lambda config: ProviderAvailability(available=True),
            )
        )
    _store(app_db, {LLM: ids[LLM], TTS: ids[TTS]})

    def boom(name):
        raise AssertionError("a local provider read the keychain")

    keystore.get = boom
    return ids


def _store(app_db, mapping):
    with app_db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                ProviderConfig(
                    provider_id=pid,
                    role="translation" if adapter.endswith("llm") else "tts",
                    adapter=adapter,
                    model="m1" if adapter.endswith("llm") else None,
                    updated_at=tx.now_iso,
                )
                for pid, adapter in mapping.items()
            ],
        )


def test_local_translation_attaches_without_ledger_spend_or_key(
    app_db, localized_source, local_providers, run_job, fake_translator
):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    job = new_translate_job(app_db, src, refs(segs))
    outcome = run_job(job.id)
    assert outcome.state == "completed", outcome
    assert len(fake_translator.calls) == 1 and fake_translator.calls[0].idempotency_key is None
    assert provider_rows(app_db) == []
    seg = get_segment(app_db.connection(), segs[0].id)
    assert seg.translated_text == "VI:一" and seg.translation_status == "complete"
    cached = get_translation_cache(app_db.connection(), fake_translator.calls[0].request_hash())
    assert cached == {segs[0].id: "VI:一", segs[1].id: "VI:二"}


def test_local_translation_line_with_chinese_needs_review(
    app_db, localized_source, local_providers, run_job, fake_translator
):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    job = new_translate_job(app_db, src, refs(segs))
    assert run_job(job.id).state == "completed"
    # FakeTranslator echoes the source text, so "VI:一" still holds a Han character.
    for s in segs:
        seg = get_segment(app_db.connection(), s.id)
        assert seg.review_status == "needs_review" and seg.translated_text.startswith("VI:")


def test_paid_translation_with_chinese_left_is_not_flagged(
    app_db, localized_source, configured_providers, run_job
):
    src, segs = localized_source([(0, 1000, "一")])
    job = new_translate_job(app_db, src, refs(segs))
    assert run_job(job.id).state == "completed"
    assert get_segment(app_db.connection(), segs[0].id).review_status != "needs_review"


def test_stale_before_inference_never_calls_the_model(
    app_db, localized_source, local_providers, run_job, fake_translator
):
    src, segs = localized_source([(0, 1000, "一")])
    job = new_translate_job(app_db, src, refs(segs))

    def edit(ctx):
        from frameflow.media.localization import translate_handler

        translate_handler._freeze(ctx)  # freeze first, then edit before the gate
        patch_source_text(app_db, segs[0].id, "改")

    outcome = run_job(job.id, before=edit)
    assert outcome.error_code == "DEPENDENCIES_STALE"
    assert fake_translator.calls == []


def test_fence_is_checked_before_inference(
    app_db, localized_source, local_providers, run_job, fake_translator
):
    from frameflow.errors import AttemptFenceRejected

    src, segs = localized_source([(0, 1000, "一")])
    job = new_translate_job(app_db, src, refs(segs))

    def fence_out(ctx):
        from frameflow.media.localization import translate_handler

        translate_handler._freeze(ctx)
        with app_db.transaction() as tx:
            tx.conn.execute("UPDATE jobs SET active_attempt_id=NULL WHERE id=?", (job.id,))

    with pytest.raises(AttemptFenceRejected):
        run_job(job.id, before=fence_out)
    assert fake_translator.calls == []


def test_cancel_before_inference(
    app_db, localized_source, local_providers, run_job, fake_translator
):
    src, segs = localized_source([(0, 1000, "一")])
    job = new_translate_job(app_db, src, refs(segs))
    with pytest.raises(JobCancelled):
        run_job(job.id, before=lambda ctx: ctx.cancel.cancel())
    assert fake_translator.calls == []


def test_edit_during_inference_keeps_result_as_cache_only(
    app_db, localized_source, local_providers, run_job, fake_translator
):
    src, segs = localized_source([(0, 1000, "一")])
    job = new_translate_job(app_db, src, refs(segs))
    fake_translator.script(
        side_effect=lambda: patch_source_text(app_db, segs[0].id, "改"), side_effect_once=True
    )
    outcome = run_job(job.id)
    assert outcome.error_code == "DEPENDENCIES_STALE"
    seg = get_segment(app_db.connection(), segs[0].id)
    assert seg.translated_text is None
    assert get_translation_cache(app_db.connection(), fake_translator.calls[0].request_hash())
    assert provider_rows(app_db) == []


def test_local_voice_without_ledger_passes_the_cancel_token(
    app_db, localized_source, local_providers, run_job, fake_tts
):
    src, segs = localized_source([(0, 3000, "一")])
    set_translations(app_db, segs, ["xin chao"])
    job = new_tts_job(app_db, src, None)
    outcome = run_job(job.id)
    assert outcome.state == "completed", outcome
    assert provider_rows(app_db) == []
    assert len(fake_tts.calls) == 1 and fake_tts.cancels[0] is not None
    assert check_voice_dependencies(app_db.connection(), src.id).ready


def test_local_voice_edit_during_synthesis_is_cache_only(
    app_db, localized_source, local_providers, run_job, fake_tts
):
    from localization.helpers import patch_translated_text

    src, segs = localized_source([(0, 3000, "一")])
    set_translations(app_db, segs, ["xin chao"])
    job = new_tts_job(app_db, src, None)
    fake_tts.script(
        side_effect=lambda: patch_translated_text(app_db, segs[0].id, "khac"),
        side_effect_once=True,
    )
    outcome = run_job(job.id)
    assert outcome.error_code == "DEPENDENCIES_STALE"
    assert provider_rows(app_db) == []
    report = check_voice_dependencies(app_db.connection(), src.id)
    assert report.missing_segment_ids == [segs[0].id]


def test_stored_local_placeholder_translates_synthesizes_and_assembles(
    app_db, localized_source, local_providers, run_job, fake_translator, fake_tts
):
    """R3: a source whose stored settings say "local" resolves to the seeded defaults."""
    _store(app_db, {"ollama": "fake_local_llm", "f5": "fake_local_tts"})
    src, segs = localized_source([(0, 3000, "一")])
    settings = localization_settings()
    settings = settings.model_copy(
        update={
            "voice": settings.voice.model_copy(update={"provider": "local"}),
            "translation_profile": settings.translation_profile.model_copy(
                update={"provider": "local"}
            ),
        }
    )
    with app_db.transaction() as tx:
        set_localization_settings(tx, src.id, settings)
    fake_translator.script(shorten_text=None)
    assert run_job(new_translate_job(app_db, src, refs(segs)).id).state == "completed"
    assert fake_translator.calls[0].request.provider_id == "ollama"
    outcome = run_job(new_tts_job(app_db, src, None).id)
    assert outcome.state == "completed", outcome
    assert fake_tts.calls[0].request.provider_id == "f5"
    report = check_voice_dependencies(app_db.connection(), src.id)
    assert report.ready and report.voice_track is not None
    stored = get_source_video(app_db.connection(), src.id).localization_settings
    assert stored.voice.provider == "local"  # never rewritten
