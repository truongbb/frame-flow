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


def test_cli_ml_runtime_status_not_needed_in_dev(capsys, monkeypatch):
    import json

    from frameflow.__main__ import main
    from frameflow.ml_runtime import loader

    monkeypatch.setattr(loader, "LOAD_RESULT", loader.LoadResult("not_needed", None, None, None, None))
    assert main(["ml-runtime", "status"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {"state": "not_needed", "reason": None}


def test_cli_ml_runtime_install_refuses_without_bundle(capsys, monkeypatch):
    from frameflow.__main__ import main
    from frameflow.ml_runtime import loader

    monkeypatch.setattr(loader, "LOAD_RESULT", loader.LoadResult("not_needed", None, None, None, None))
    assert main(["ml-runtime", "install"]) == 1
