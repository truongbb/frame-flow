import os
import sqlite3
import subprocess
import sys

import pytest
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
    values = annotate_thresholds(platform="mac", peak_tree_rss_bytes=9 * 1024**3, installed_ram_bytes=16 * 1024**3, min_free_disk_bytes=25 * 1024**3, source_duration_ms=300_000, per_kind_ms={"render": 500_000})
    assert values["peak_memory"] == "exceeds"
    assert values["free_disk"] == "within"
    assert values["render_speed"] == "within"
    assert set(values.values()) <= {"within", "exceeds", "not measured"}


def test_wait_for_stage_returns_running_job_and_times_out(app_data_dir, make_job):
    job = make_job(kind="tts", state="running")
    assert wait_for_stage(app_data_dir, kind=JobKind.tts, settle_s=0, timeout_s=2).id == job.id
    with pytest.raises(TimeoutError):
        wait_for_stage(app_data_dir, kind=JobKind.render, settle_s=0, timeout_s=0.1, poll_s=0.05)
