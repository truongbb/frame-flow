"""A run that starts at the voice step treats the translation as approved."""

import pytest
from frameflow.ai import runs, tools
from frameflow.ai.prompts import VOICE_START_GUIDANCE, workflow_prompt

pytest_plugins = ("tests.engine.ai.test_runs", "tests.engine.localization.conftest")


def _review_types(gate):
    return {i["type"] for i in gate["issues"]}


def test_readiness_requires_source_and_translation_reviews_by_default(
    run_context, localized_source, configured_providers
):
    ctx, create = run_context
    source, _ = localized_source([(0, 400, "长句")], duration_ms=3000)
    create(source)
    run = runs.claim(ctx.db)
    assert {"source_review_required", "translation_review_required"} <= _review_types(
        tools.readiness(ctx, run)
    )


def test_voice_start_skips_source_and_translation_review(
    run_context, localized_source, configured_providers
):
    ctx, create = run_context
    source, _ = localized_source([(0, 400, "长句")], duration_ms=3000)
    create(source)
    run = runs.claim(ctx.db)
    run["checkpoint"] = {**run["checkpoint"], "start_from": "voice"}
    types = _review_types(tools.readiness(ctx, run))
    assert not types & {"source_review_required", "translation_review_required"}
    assert "speech_plan_required" in types  # the voice work still has to happen


def test_voice_start_prompt_says_the_translation_is_approved(monkeypatch):
    monkeypatch.setattr(tools, "source_context", lambda ctx, run: {})
    ctx = type("Ctx", (), {"db": type("DB", (), {"connection": lambda self: None})()})()
    base = {"max_turns": 1, "max_repairs": 1, "goal": None, "voice_engine": "f5"}
    default = tools.initial_context(ctx, {**base, "checkpoint": {}})
    assert default[0]["content"] == workflow_prompt("f5")
    voice = tools.initial_context(ctx, {**base, "checkpoint": {"start_from": "voice"}})
    assert VOICE_START_GUIDANCE in voice[0]["content"]
    assert "translation is approved" in voice[1]["content"]
    note = tools.initial_context(
        ctx, {**base, "goal": "giữ tên riêng", "checkpoint": {"start_from": "voice"}}
    )
    assert "giữ tên riêng" in note[1]["content"]


@pytest.mark.parametrize("value", [None, "translate"])
def test_other_starts_keep_the_full_prompt(value):
    assert workflow_prompt("f5", start_from=value) == workflow_prompt("f5")
