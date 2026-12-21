import pytest
from frameflow.ai import runs
from frameflow.ai.contracts import AITurn

from tests.engine.ai.test_runs import _coordinator, _drain

pytest_plugins = ("tests.engine.ai.test_runs",)


@pytest.mark.parametrize("progress", ["editor", "speech", "none"])
def test_review_failure_followed_by_repair_gets_a_fresh_review_turn(
    run_context, source_with_active_set, project, progress
):
    ctx, create = run_context
    source, _ = source_with_active_set
    view = create(source, max_turns=10, max_repairs=3)
    turns = []

    def generate(*_args, **_kwargs):
        turns.append(len(turns) + 1)
        names = {
            1: ["record_failed_review"],
            2: ["record_failed_review", "repair_speech"],
            3: ["record_passing_review"],
        }.get(len(turns), [])
        calls = [{"id": f"t{len(turns)}-{i}", "name": name, "arguments": {}}
                 for i, name in enumerate(names)]
        return AITurn({"role": "assistant", "tool_calls": calls}, calls, {})

    def dispatch(_ctx, run, name, _args):
        if name == "record_failed_review":
            return {"status": "error", "issues": [
                {"issue": "timing_overflow", "summary": "u4 exceeds its slot", "status": "open"}
            ]}
        if name == "repair_speech" and progress != "none":
            with ctx.db.transaction() as tx:
                runs.assert_run_write(tx, run)
                if progress == "editor":
                    tx.conn.execute("UPDATE source_videos SET editor_revision=editor_revision+1 WHERE id=?", (source.id,))
                    tx.conn.execute("UPDATE ai_runs SET expected_editor_revision=expected_editor_revision+1 WHERE id=?", (run["id"],))
                else:
                    tx.conn.execute(
                        "INSERT INTO ai_speech_plans VALUES (?, ?, ?, ?, ?, ?)",
                        (source.id, 1, run["expected_editor_revision"], run["id"], "[]", tx.now_iso),
                    )
            return {"status": "ok", "applied_revision": run["expected_editor_revision"] + (progress == "editor")}
        return {"status": "ok"}

    _drain(_coordinator(ctx, generate, dispatch))
    final = runs.get_run(ctx, project.id, view.id)
    if progress != "none":
        assert final.state == "completed", final.error_detail
        assert len(turns) == 4
        assert final.repair_count == 2
    else:
        assert final.state == "waiting_review"
        assert len(turns) == 2
        assert "did not resolve" in final.error_detail
