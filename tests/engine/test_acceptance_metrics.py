import json
import os
import sqlite3
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from frameflow.acceptance.cli import _validate_baseline, _validate_summary, main
from frameflow.acceptance.metrics import annotate_thresholds, open_read_only, sample_process_tree
from frameflow.acceptance.stages import wait_for_stage
from frameflow.domain.enums import JobKind


def test_open_read_only_cannot_write(app_db, app_data_dir):
    conn = open_read_only(app_data_dir)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("UPDATE projects SET name='x'")
    finally:
        conn.close()


def test_sample_process_tree_includes_child_pid():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert child.pid in sample_process_tree(os.getpid()).pids
    finally:
        child.kill()
        child.wait()


def test_annotate_thresholds_are_measurements_not_pass_words():
    values = annotate_thresholds(
        platform="mac",
        peak_tree_rss_bytes=9 * 1024**3,
        installed_ram_bytes=16 * 1024**3,
        min_free_disk_bytes=25 * 1024**3,
        source_duration_ms=300_000,
        per_kind_ms={"render": 500_000},
    )
    assert values["peak_memory"] == "exceeds"
    assert values["free_disk"] == "within"
    assert values["render_speed"] == "within"
    assert set(values.values()) <= {"within", "exceeds", "not measured"}


def test_wait_for_stage_returns_running_job_and_times_out(app_data_dir, make_job):
    job = make_job(kind="tts", state="running")
    assert wait_for_stage(app_data_dir, kind=JobKind.tts, settle_s=0, timeout_s=2).id == job.id
    with pytest.raises(TimeoutError):
        wait_for_stage(app_data_dir, kind=JobKind.render, settle_s=0, timeout_s=0.1, poll_s=0.05)


def test_evidence_validators_reject_malformed_and_stale_records(tmp_path: Path):
    app = tmp_path / "app"
    project = tmp_path / "project"
    models = app / "models"
    for path in (app, project, models):
        path.mkdir()
    baseline = {
        "schema_version": 1,
        "recorded_at_ms": 1_000,
        "platform": "mac",
        "installed_ram_bytes": 8 * 1024**3,
        "directories": {
            name: {"path": str(path), "size_bytes": 0, "free_bytes": 1}
            for name, path in (("app_data", app), ("project", project), ("models", models))
        },
    }
    assert _validate_baseline(baseline, app_data=app, project_root=project)["schema_version"] == 1
    for bad in (
        None,
        [],
        {"schema_version": 1},
        {**baseline, "platform": "linux"},
        {**baseline, "installed_ram_bytes": -1},
        {**baseline, "directories": []},
        {**baseline, "directories": {"app_data": 3, "project": {}, "models": {}}},
    ):
        with pytest.raises(ValueError):
            _validate_baseline(bad, app_data=app, project_root=project)
    wrong = deepcopy(baseline)
    wrong["directories"]["app_data"]["path"] = str(project)
    with pytest.raises(ValueError, match="does not match"):
        _validate_baseline(wrong, app_data=app, project_root=project)
    csv = tmp_path / "rss.csv"
    csv.write_text("t_ms\n", encoding="utf-8")
    summary = {
        "schema_version": 1,
        "batch_id": "batch",
        "root_pid": 1,
        "csv_path": str(csv),
        "started_at_ms": 2_000,
        "finished_at_ms": 3_000,
        "sample_count": 1,
        "peak_tree_rss_bytes": 0,
        "peak_system_used_bytes": 0,
        "min_free_disk_bytes": 0,
    }
    assert (
        _validate_summary(
            summary,
            path=tmp_path / "rss-summary.json",
            batch_id="batch",
            baseline_recorded_at=1_000,
        )["sample_count"]
        == 1
    )
    for bad in (
        None,
        [],
        {"schema_version": 1},
        {**summary, "batch_id": "other"},
        {**summary, "finished_at_ms": 1_000},
        {**summary, "started_at_ms": 999},
        {**summary, "sample_count": 0},
        {**summary, "sample_count": "2"},
        {**summary, "peak_tree_rss_bytes": -1},
        {**summary, "csv_path": str(tmp_path / "missing.csv")},
    ):
        with pytest.raises(ValueError):
            _validate_summary(
                bad,
                path=tmp_path / "rss-summary.json",
                batch_id="batch",
                baseline_recorded_at=1_000,
            )


def test_batch_report_cli_rejects_bad_evidence_before_creating_report(
    app_db, app_data_dir, make_batch, tmp_path, capsys
):
    batch = make_batch()
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(["invalid"]), encoding="utf-8")
    rss_path = tmp_path / "rss-summary.json"
    rss_path.write_text("{}", encoding="utf-8")
    output = tmp_path / "report.md"
    code = main(
        [
            "batch-report",
            "--app-data",
            str(app_data_dir),
            "--batch-id",
            batch.id,
            "--baseline",
            str(baseline_path),
            "--rss",
            str(rss_path),
            "--out",
            str(output),
        ]
    )
    assert code == 1 and not output.exists()
    assert "Baseline must be" in capsys.readouterr().out
