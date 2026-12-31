from frameflow.ai import tools
from frameflow.ai.prompts import BATCH_GUIDANCE, WORKFLOW_PROMPT, workflow_prompt


def test_prompt_never_mentions_render_final():
    text = workflow_prompt()
    assert text == WORKFLOW_PROMPT
    assert "render_final" not in text
    assert "finish_run" in text
    assert BATCH_GUIDANCE in text


def test_prompt_names_orchestration_tools():
    text = workflow_prompt()
    for name in (
        "run_extraction",
        "run_separation",
        "list_voice_references",
        "select_voice_reference",
        "set_subtitle_layout",
        "apply_segment_changes",
    ):
        assert name in text


def test_prompt_starts_from_what_exists_and_keeps_what_the_user_set():
    text = workflow_prompt()
    for phrase in (
        "re-run",
        "start from",
        "locked_segment_ids",
        "subtitle_style_fields",
        "subtitle_box",
        "subtitle_region_changed_since_extraction",
        "kept_user_settings",
    ):
        assert phrase in text, phrase


def test_completion_gate_needs_a_reviewed_preview_not_a_final(monkeypatch):
    def fake_readiness(ctx, run, *, include_preview=False):
        assert include_preview
        return {"status": "pass", "issues": []}

    monkeypatch.setattr(tools, "readiness", fake_readiness)
    assert tools.check_completion(None, {})["status"] == "pass"


def test_initial_context_uses_the_prompt_and_goal(monkeypatch):
    monkeypatch.setattr(tools, "source_context", lambda ctx, run: {})
    base = {"max_turns": 1, "max_repairs": 1, "goal": None, "voice_engine": "f5"}
    ctx = type("Ctx", (), {"db": type("DB", (), {"connection": lambda self: None})()})()
    messages = tools.initial_context(ctx, base)
    assert messages[0]["content"] == workflow_prompt("f5")
    assert "final" not in messages[1]["content"].lower()
    custom = tools.initial_context(ctx, {**base, "goal": "giữ tên riêng"})
    assert "giữ tên riêng" in custom[1]["content"]


def test_a_connection_that_cannot_hear_is_told_how_audio_evidence_arrives():
    from frameflow.ai.prompts import NO_AUDIO_INPUT_GUIDANCE, workflow_prompt

    assert NO_AUDIO_INPUT_GUIDANCE not in workflow_prompt()
    deaf = workflow_prompt(hears_audio=False)
    assert NO_AUDIO_INPUT_GUIDANCE in deaf and "audio_transcript" in deaf
