import pytest
from frameflow.ai import prompts, tools
from frameflow.ai.prompts import BATCH_GUIDANCE, WORKFLOW_PROMPT, workflow_prompt


def test_manual_prompt_is_unchanged():
    assert workflow_prompt("manual_tab") is WORKFLOW_PROMPT
    assert "render_final" in WORKFLOW_PROMPT


@pytest.mark.parametrize("mode", ["ai_review", "ai_auto"])
def test_ai_prompts_never_mention_render_final(mode):
    text = workflow_prompt(mode)
    assert "render_final" not in text
    assert "finish_run" in text
    assert BATCH_GUIDANCE in text


def test_ai_auto_prompt_names_orchestration_tools():
    text = workflow_prompt("ai_auto")
    for name in (
        "run_extraction",
        "run_separation",
        "list_voice_references",
        "select_voice_reference",
        "set_subtitle_layout",
        "apply_segment_changes",
    ):
        assert name in text
    assert "run_extraction" not in workflow_prompt("ai_review")


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        prompts.workflow_prompt("bogus")


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("ai_auto", "pass"), ("ai_review", "pass"), ("manual_tab", "incomplete")],
)
def test_completion_gate_requires_final_only_for_manual(monkeypatch, mode, expected):
    def fake_readiness(ctx, run, *, include_preview=False, include_final=False):
        assert include_preview
        return {"status": "incomplete" if include_final else "pass", "issues": []}

    monkeypatch.setattr(tools, "readiness", fake_readiness)
    assert tools.check_completion(None, {"mode": mode})["status"] == expected


def test_initial_context_uses_mode_prompt_and_goal(monkeypatch):
    monkeypatch.setattr(tools, "source_context", lambda ctx, run: {})
    base = {"max_turns": 1, "max_repairs": 1, "goal": None, "voice_engine": "f5"}
    auto = tools.initial_context(
        type("Ctx", (), {"db": type("DB", (), {"connection": lambda self: None})()})(),
        {**base, "mode": "ai_auto"},
    )
    assert auto[0]["content"] == workflow_prompt("ai_auto", "f5")
    assert "final" not in auto[1]["content"].lower()
    manual = tools.initial_context(
        type("Ctx", (), {"db": type("DB", (), {"connection": lambda self: None})()})(),
        {**base, "mode": "manual_tab"},
    )
    assert manual[0]["content"] == workflow_prompt("manual_tab", "f5")
    assert "final video" in manual[1]["content"]
