import io

from frameflow.cli import default_worker_factory, run_command


def test_missing_preset_returns_two(tmp_path):
    out = io.StringIO()
    assert (
        run_command(
            [
                "--project",
                str(tmp_path / "project"),
                "--app-data",
                str(tmp_path / "data"),
                "--preset",
                "missing",
                "a.mp4",
            ],
            stdout=out,
        )
        == 2
    )


def test_factory_uses_db(app_context):
    w = default_worker_factory(app_context)
    assert w.db is app_context.db
