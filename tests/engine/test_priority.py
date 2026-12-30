import os
import subprocess
import sys

import pytest
from frameflow.jobs import priority
from media_helpers import plain_run

SHOW = [sys.executable, "-c", "import os; print(os.getpriority(os.PRIO_PROCESS, 0))"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX priorities")
def test_heavy_child_processes_give_way_to_the_rest_of_the_computer():
    # The child may read its priority before it is lowered, so it waits a moment first.
    argv = [SHOW[0], "-c", "import time; time.sleep(0.3); " + SHOW[2]]
    expected = max(os.getpriority(os.PRIO_PROCESS, 0), priority.NICENESS)
    assert int(plain_run(argv).stdout) == expected
    assert int(priority.run_background(argv, timeout_s=10).stdout) == expected


def test_run_background_reports_failure_and_stops_at_its_time_limit():
    failed = priority.run_background(
        [sys.executable, "-c", "import sys; sys.stderr.write('no'); sys.exit(3)"], timeout_s=10
    )
    assert (failed.returncode, failed.stderr) == (3, b"no")
    with pytest.raises(subprocess.TimeoutExpired):
        priority.run_background([sys.executable, "-c", "import time; time.sleep(30)"], timeout_s=0.3)


def test_windows_children_start_hidden_and_below_normal(monkeypatch):
    monkeypatch.setattr(priority.sys, "platform", "win32")
    assert priority.background_flags() == 0x08000000 | 0x00004000


@pytest.mark.parametrize(
    "logical,physical,expected", [(16, 8, 8), (8, 8, 6), (4, 2, 2), (2, 2, 1), (1, None, 1)]
)
def test_models_leave_processor_threads_free(monkeypatch, logical, physical, expected):
    import psutil

    monkeypatch.setattr(priority.os, "cpu_count", lambda: logical)
    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: physical)
    assert priority.inference_threads() == expected


@pytest.mark.parametrize("own,limited", [(16, 6), (4, 4)])
def test_pytorch_threads_are_only_ever_lowered(monkeypatch, own, limited):
    class Torch:
        threads = own

        def get_num_threads(self):
            return self.threads

        def set_num_threads(self, count):
            self.threads = count

    monkeypatch.setattr(priority, "inference_threads", lambda: 6)
    torch = Torch()
    priority.limit_torch_threads(torch)
    assert torch.threads == limited


def test_pytorch_threads_follow_the_job_share_but_never_exceed_its_own_choice(monkeypatch):
    from frameflow.media import compute

    class Torch:
        threads = 8

        def get_num_threads(self):
            return self.threads

        def set_num_threads(self, count):
            self.threads = count

    monkeypatch.setattr(priority, "inference_threads", lambda: 6)
    monkeypatch.setattr(priority, "physical_cores", lambda: 8)
    torch = Torch()
    with compute.task_compute_scope(isolated=True, cpu_threads=2):
        priority.limit_torch_threads(torch)
    assert torch.threads == 2  # four heavy jobs share eight cores
    priority.limit_torch_threads(torch)
    assert torch.threads == 6  # a lone job gets its share back, still below torch's own 8
