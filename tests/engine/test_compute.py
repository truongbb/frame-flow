from frameflow.media import compute


def test_gpu_busy_uses_cpu_and_keeps_that_decision_for_the_job():
    assert compute._inference.acquire(blocking=False)
    try:
        with compute.task_compute_scope():
            assert compute.choose_accelerator("cuda") == "cpu"
            compute._inference.release()
            try:
                assert compute.choose_accelerator("cuda") == "cpu"
            finally:
                assert compute._inference.acquire(blocking=False)
    finally:
        compute._inference.release()


def test_claim_is_released_after_exception(monkeypatch):
    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: True)
    try:
        with compute.task_compute_scope():
            assert compute.choose_accelerator("cuda") == "cuda"
            raise ValueError("test")
    except ValueError:
        pass
    assert compute._inference.acquire(blocking=False)
    compute._inference.release()


def test_external_gpu_pressure_uses_cpu(monkeypatch):
    monkeypatch.setattr(compute, "nvidia_has_headroom", lambda: False)
    with compute.task_compute_scope():
        assert compute.choose_accelerator("cuda") == "cpu"


def test_parallel_jobs_own_separate_model_policies():
    from frameflow.media.local_resources import local_resources

    with compute.task_compute_scope(isolated=True):
        first = local_resources()
        with compute.task_compute_scope(isolated=True):
            second = local_resources()
        assert first is not second
        assert first.lease is not second.lease
