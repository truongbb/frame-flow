import pytest
from frameflow.ai.prompts import workflow_prompt
from frameflow.ai.schemas import SpeechUtterance
from frameflow.domain.voice_engine import VoiceEngine
from pydantic import ValidationError


def test_prompt_mentions_seed_only_for_seedable_engines():
    assert "seed_variant" in workflow_prompt(VoiceEngine.vizip)
    assert "seed_variant" not in workflow_prompt(VoiceEngine.f5)


def test_seed_variant_is_bounded():
    body = {
        "id": "u",
        "segment_ids": ["s"],
        "spoken_text": "hi",
        "start_ms": 0,
        "end_ms": 1000,
        "voice_enabled": True,
    }
    assert SpeechUtterance(**body).seed_variant == 0
    assert SpeechUtterance(**body, seed_variant=99).seed_variant == 99
    with pytest.raises(ValidationError):
        SpeechUtterance(**body, seed_variant=100)


pytest_plugins = ("tests.engine.ai.test_runs", "tests.engine.localization.conftest")


def test_ai_run_keeps_engine_frozen_at_start(run_context, localized_source):
    from frameflow.ai import runs
    from frameflow.db.repositories.workflow import set_source_voice_engine

    ctx, create = run_context
    source, _ = localized_source([(0, 1000, "hi")])
    create(source)
    run = runs.claim(ctx.db)
    assert runs.run_voice_engine(run) == VoiceEngine.vizip
    with ctx.db.transaction() as tx:
        set_source_voice_engine(tx, source.id, VoiceEngine.f5)
    assert runs.run_voice_engine(run, ctx.db.connection()) == VoiceEngine.vizip
    legacy = {k: v for k, v in run.items() if k != "voice_engine"}
    assert runs.run_voice_engine(legacy, ctx.db.connection()) == VoiceEngine.f5


@pytest.mark.parametrize(
    "reason,detail",
    [
        ("LOCAL_MODEL_MISSING", "ViZipVoice is not installed. Open Models to install it"),
        ("LOCAL_PROVIDER_UNAVAILABLE", "Unsupported test platform"),
    ],
)
def test_ai_synthesis_pauses_when_engine_not_installed(
    run_context,
    localized_source,
    configured_providers,
    localization_runtime,
    monkeypatch,
    reason,
    detail,
):
    from frameflow.ai import content, media_bridge, runs
    from frameflow.db.repositories.sources import get_source_video, set_localization_settings

    # The saved-reference gate comes first and has its own test; this one needs the engine check.
    monkeypatch.setattr(media_bridge, "_ai_auto_voice_refusal", lambda *a, **k: None)
    ctx, create = run_context
    source, cues = localized_source([(0, 1000, "hi")])
    from frameflow.media.localization.provider_settings import seed_default_providers
    from frameflow.providers.registry import default_registry

    seed_default_providers(ctx.db)
    for spec in default_registry().adapters():
        localization_runtime.registry.register(spec)
    from dataclasses import replace

    from frameflow.errors import ErrorCode
    from frameflow.providers.base import ProviderAvailability

    spec = localization_runtime.registry.get("vizip_local")
    localization_runtime.registry.register(
        replace(
            spec,
            availability=lambda config: ProviderAvailability(
                available=False, reason=ErrorCode(reason), detail=detail
            ),
        )
    )
    # Set a clone voice without loading a model.
    with ctx.db.transaction() as tx:
        settings = source.localization_settings.model_copy(
            update={
                "voice": source.localization_settings.voice.model_copy(
                    update={"provider": "vizip", "model": "default"}
                )
            }
        )
        set_localization_settings(tx, source.id, settings)
    source = get_source_video(ctx.db.connection(), source.id)
    create(source)
    run = runs.claim(ctx.db)
    content.save_speech_plan(
        ctx,
        run,
        [
            {
                "id": "u",
                "segment_ids": [cues[0].id],
                "spoken_text": "hi",
                "start_ms": 0,
                "end_ms": 1000,
                "voice_enabled": True,
            }
        ],
        "plan",
    )
    run["command_id"] = "synth"
    result = media_bridge.synthesize(ctx, run)
    assert result["status"] == "waiting_review"
    assert result["issues"][0] == {
        "type": "voice_engine_not_installed",
        "detail": detail,
    }
