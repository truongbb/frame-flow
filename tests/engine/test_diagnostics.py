import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from frameflow.api.capabilities import BackendAvailability
from frameflow.diagnostics import (
    LOW_DISK_BYTES,
    DiagnosticInputs,
    collect_issues,
    gather_diagnostic_inputs,
)
from frameflow.media.tools import FfmpegTools
from frameflow.runtime import RuntimeInfo

REPO = Path(__file__).resolve().parents[2]


def available() -> BackendAvailability:
    return BackendAvailability(status="available", backend="x")


def unavailable(detail: str) -> BackendAvailability:
    return BackendAvailability(status="unavailable", detail=detail)


def inputs(**overrides: object) -> DiagnosticInputs:
    base = DiagnosticInputs(
        platform="darwin",
        runtime=RuntimeInfo(
            mechanism="pbs-uv", python_version="3.12.8", executable="/x/python3", utf8_mode=True
        ),
        ffmpeg=FfmpegTools(ffmpeg=Path("/x/ffmpeg"), ffprobe=Path("/x/ffprobe")),
        ffmpeg_integrity="verified",
        ytdlp_version="2026.01.01",
        backends={"ocr": available(), "asr": available(), "separation": available()},
        models_installed=[True],
        models_dir_writable=True,
        free_disk_bytes=100 * 1024**3,
        selected_encoder="h264_videotoolbox",
        cuda_status="unavailable",
        credentials_dir_mode=0o700,
    )
    return dataclasses.replace(base, **overrides)  # type: ignore[arg-type]


def codes(issues):
    return [i.code for i in issues]


def test_healthy_inputs_produce_no_issues():
    assert collect_issues(inputs()) == []


def test_missing_ffmpeg_is_error_with_action():
    [i] = collect_issues(inputs(ffmpeg=FfmpegTools(ffmpeg=None, ffprobe=Path("/x/ffprobe"))))
    assert (i.code, i.severity, i.area) == ("FFMPEG_MISSING", "error", "ffmpeg")
    assert i.action.startswith("Reinstall FrameFlow")
    assert i.summary == "FFmpeg was not found."


def test_missing_ffprobe_uses_same_action():
    [i] = collect_issues(inputs(ffmpeg=FfmpegTools(ffmpeg=Path("/x/ffmpeg"), ffprobe=None)))
    assert (i.code, i.summary) == ("FFPROBE_MISSING", "ffprobe was not found.")
    assert i.action == (
        "Reinstall FrameFlow. In development, set FRAMEFLOW_FFMPEG_DIR or put FFmpeg on PATH."
    )


def test_integrity_mismatch_and_missing_ytdlp_are_errors():
    issues = collect_issues(inputs(ffmpeg_integrity="mismatch", ytdlp_version=None))
    assert [(i.code, i.severity, i.area) for i in issues] == [
        ("FFMPEG_INTEGRITY_FAILED", "error", "ffmpeg"),
        ("YTDLP_MISSING", "error", "yt-dlp"),
    ]
    assert collect_issues(inputs(ffmpeg_integrity="unpinned")) == []


def test_backend_unavailable_severity_by_area():
    issues = collect_issues(
        inputs(
            backends={
                "ocr": unavailable("not installed"),
                "asr": available(),
                "separation": unavailable("not installed"),
            }
        )
    )
    assert [(i.code, i.area, i.severity) for i in issues] == [
        ("BACKEND_UNAVAILABLE", "ocr", "warning"),
        ("BACKEND_UNAVAILABLE", "separation", "info"),
    ]
    assert issues[0].summary == "OCR is unavailable: not installed."
    assert issues[0].action == (
        "Install a model in Settings → Models, then restart the engine from Diagnostics."
    )


def test_unverified_backend_is_not_reported():
    unverified = BackendAvailability(status="unverified")
    assert collect_issues(inputs(backends={"asr": unverified})) == []


def test_no_models_installed_only_when_models_listed():
    assert codes(collect_issues(inputs(models_installed=[False, False]))) == ["NO_MODELS_INSTALLED"]
    assert collect_issues(inputs(models_installed=[])) == []


def test_models_dir_unwritable_is_error():
    [i] = collect_issues(inputs(models_dir_writable=False))
    assert (i.code, i.severity, i.area) == ("MODELS_DIR_UNWRITABLE", "error", "models")


def test_low_disk_uses_20_gib_threshold():
    assert LOW_DISK_BYTES == 20 * 1024**3
    assert collect_issues(inputs(free_disk_bytes=20 * 1024**3)) == []
    [i] = collect_issues(inputs(free_disk_bytes=5 * 1024**3))
    assert i.code == "DISK_SPACE_LOW" and i.summary == "Less than 20 GiB free (5.0 GiB)."
    assert collect_issues(inputs(free_disk_bytes=20 * 1024**3 - 1))[0].code == "DISK_SPACE_LOW"


def test_encoder_none_is_error_and_libx264_is_info():
    [none] = collect_issues(inputs(selected_encoder=None))
    assert (none.code, none.severity, none.area) == ("ENCODER_UNAVAILABLE", "error", "encoder")
    [cpu] = collect_issues(inputs(selected_encoder="libx264"))
    assert (cpu.code, cpu.severity) == ("CPU_ENCODER_FALLBACK", "info")


def test_cuda_info_only_on_windows():
    assert collect_issues(inputs(platform="darwin", cuda_status="unavailable")) == []
    [i] = collect_issues(
        inputs(platform="windows", cuda_status="unavailable", selected_encoder="h264_nvenc")
    )
    assert (i.code, i.severity, i.area) == ("CUDA_UNAVAILABLE", "info", "gpu")
    assert collect_issues(inputs(platform="windows", cuda_status="available")) == []


def test_credentials_dir_mode_checked_only_when_known():
    assert collect_issues(inputs(credentials_dir_mode=None)) == []
    [i] = collect_issues(inputs(credentials_dir_mode=0o755))
    assert (i.code, i.severity, i.area) == ("CREDENTIALS_DIR_NOT_PRIVATE", "error", "security")


def test_runtime_not_utf8_ignored_in_dev():
    bad = RuntimeInfo(mechanism="pbs-uv", python_version="3.12.8", executable="x", utf8_mode=False)
    assert codes(collect_issues(inputs(runtime=bad))) == ["RUNTIME_NOT_UTF8"]
    dev = bad.model_copy(update={"mechanism": "dev"})
    assert collect_issues(inputs(runtime=dev)) == []


def test_issues_sorted_error_warning_info():
    issues = collect_issues(
        inputs(
            selected_encoder="libx264",
            free_disk_bytes=1,
            ytdlp_version=None,
            ffmpeg=FfmpegTools(ffmpeg=None, ffprobe=None),
        )
    )
    assert [(i.severity, i.code) for i in issues] == [
        ("error", "FFMPEG_MISSING"),
        ("error", "FFPROBE_MISSING"),
        ("error", "YTDLP_MISSING"),
        ("warning", "DISK_SPACE_LOW"),
        ("info", "CPU_ENCODER_FALLBACK"),
    ]


def test_probe_derived_issues_wait_for_probe_completion():
    pending = inputs(
        probes_complete=False,
        backends={"ocr": unavailable("not installed")},
        selected_encoder=None,
        ffmpeg_integrity="mismatch",
        platform="windows",
    )
    assert collect_issues(pending) == []
    assert codes(collect_issues(inputs(probes_complete=False, ytdlp_version=None))) == [
        "YTDLP_MISSING"
    ]


def test_gather_reads_models_dir_and_credentials_mode(app_context, tmp_path):
    ctx = app_context
    got = gather_diagnostic_inputs(ctx)
    assert got.free_disk_bytes > 0
    assert got.models_dir_writable is True  # models dir not created yet: parent is writable
    assert not ctx.settings.models_path.exists()  # the write probe leaves no folder behind
    assert got.probes_complete is False
    if sys.platform != "win32":
        assert got.credentials_dir_mode is None
        creds = ctx.settings.app_data_dir / "tmp" / "credentials"
        creds.mkdir(parents=True)
        os.chmod(creds, 0o755)
        assert gather_diagnostic_inputs(ctx).credentials_dir_mode == 0o755


def test_gather_flags_models_dir_that_is_a_file(app_context):
    ctx = app_context
    ctx.settings.models_path.parent.mkdir(parents=True, exist_ok=True)
    ctx.settings.models_path.write_text("not a folder", encoding="utf-8")
    assert gather_diagnostic_inputs(ctx).models_dir_writable is False


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX permissions")
def test_gather_flags_read_only_models_dir(app_context):
    ctx = app_context
    ctx.settings.models_path.mkdir(parents=True)
    os.chmod(ctx.settings.models_path, 0o500)
    try:
        assert gather_diagnostic_inputs(ctx).models_dir_writable is False
    finally:
        os.chmod(ctx.settings.models_path, 0o700)


def test_capabilities_route_includes_issues_and_models_dir(api_client, sidecar_settings):
    b = api_client.get("/capabilities").json()
    assert b["models_dir"] == str(sidecar_settings.models_dir)
    assert isinstance(b["issues"], list) and b["free_disk_bytes"] > 0
    assert isinstance(b["models"], list)  # M3 live models stay in the response
    for issue in b["issues"]:
        assert set(issue) == {"code", "severity", "area", "summary", "action"}


def test_doctor_exits_1_when_an_error_issue_exists(tmp_path):
    empty = tmp_path / "ffmpeg"
    empty.mkdir()
    env = {
        **os.environ,
        "FRAMEFLOW_FFMPEG_DIR": str(empty),
        "FRAMEFLOW_APP_DATA": str(tmp_path / "app"),
        "PYTHONPATH": str(REPO / "engine"),
    }
    out = subprocess.run(
        [sys.executable, "-m", "frameflow", "doctor"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert out.returncode == 1, out.stderr
    body = json.loads(out.stdout)
    assert "FFMPEG_MISSING" in [i["code"] for i in body["issues"]]
    assert body["models_dir"] == str(tmp_path / "app" / "models")


def test_encoder_rules_wait_for_a_registered_encoder_probe():
    # No render milestone registered an encoder probe: None means "not probed", not "none works".
    assert collect_issues(inputs(selected_encoder=None, encoder_probed=False)) == []
    assert collect_issues(inputs(selected_encoder="libx264", encoder_probed=False)) == []


def test_gather_reports_whether_an_encoder_probe_is_registered(app_context):
    assert gather_diagnostic_inputs(app_context).encoder_probed is False
    app_context.probes.set_selected_encoder_probe(lambda: "libx264")
    assert gather_diagnostic_inputs(app_context).encoder_probed is True


def test_doctor_does_not_report_unprobed_encoder(tmp_path):
    env = {
        **os.environ,
        "FRAMEFLOW_APP_DATA": str(tmp_path / "app"),
        "PYTHONPATH": str(REPO / "engine"),
    }
    out = subprocess.run(
        [sys.executable, "-m", "frameflow", "doctor"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert "ENCODER_UNAVAILABLE" not in [i["code"] for i in json.loads(out.stdout)["issues"]]


def test_unavailable_local_providers_are_reported_with_their_hint():
    issues = collect_issues(
        inputs(
            local_providers=[
                ("ollama", "translation", "LOCAL_PROVIDER_UNAVAILABLE", "Install Ollama, start it"),
                ("f5", "tts", "LOCAL_MODEL_MISSING", "Install the F5 model in Models"),
            ]
        )
    )
    assert codes(issues) == ["LOCAL_PROVIDER_UNAVAILABLE", "LOCAL_PROVIDER_UNAVAILABLE"]
    by_area = {i.area: i for i in issues}
    assert by_area["translation"].action == "Install Ollama, start it"
    assert "model is missing" in by_area["tts"].summary
    assert all(i.severity == "warning" for i in issues)


def test_seeded_local_providers_appear_in_diagnostics(app_context, app_db):
    from frameflow.diagnostics import local_provider_issues
    from frameflow.media.localization.provider_settings import seed_default_providers
    from frameflow.providers.registry import default_registry
    from frameflow.providers.runtime import LocalizationRuntime, configure_localization_runtime

    seed_default_providers(app_context.db)
    configure_localization_runtime(
        LocalizationRuntime(registry=default_registry(), keystore=app_context.keystore, audio=None)
    )
    try:
        found = {(p, r) for p, r, _, _ in local_provider_issues(app_context)}
    finally:
        configure_localization_runtime(None)
    # Tests point Ollama at a closed port and have no F5 runtime models: both not ready.
    assert found == {("ollama", "translation"), ("f5", "tts"), ("vizip", "tts"), ("vieneu", "tts")}


def test_capabilities_report_the_gpu_devices_and_pack(api_client, monkeypatch):
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(gpu_runtime, "ocr_device_report", lambda: gpu_runtime.DeviceReport("directml", "DirectML (RTX)"))
    monkeypatch.setattr(gpu_runtime, "asr_device_report", lambda: gpu_runtime.DeviceReport("cpu", "cublas64_12.dll not found; install the NVIDIA GPU pack"))
    monkeypatch.setattr(gpu_runtime, "nvidia_gpu_name", lambda: "RTX, 6 GB")
    monkeypatch.setattr(gpu_runtime, "pack_offered", lambda: True)
    monkeypatch.setattr(gpu_runtime, "pack_state", lambda: gpu_runtime.GpuPackState("not_installed"))
    gpu = api_client.get("/capabilities").json()["gpu"]
    assert gpu == {
        "nvidia_gpu": "RTX, 6 GB",
        "ocr_directml_disabled": None,
        "ocr": {"device": "directml", "detail": "DirectML (RTX)"},
        "asr": {"device": "cpu", "detail": "cublas64_12.dll not found; install the NVIDIA GPU pack"},
        "cuda_pack": {"status": "not_installed", "detail": None, "offered": True},
    }
    assert api_client.get("/gpu-pack").json() == gpu["cuda_pack"]
    started = []
    monkeypatch.setattr(gpu_runtime, "install_pack", lambda: started.append(1))
    assert api_client.post("/gpu-pack/install").status_code == 200 and started == [1]


def test_gpu_pack_install_is_refused_quietly_where_it_is_not_offered(api_client, monkeypatch):
    from frameflow.media import gpu_runtime

    monkeypatch.setattr(gpu_runtime, "install_pack", lambda: pytest.fail("must not install"))
    body = api_client.post("/gpu-pack/install").json()
    assert body["status"] == "unsupported" and body["offered"] is False
    assert api_client.get("/capabilities").json()["gpu"]["cuda_pack"]["offered"] is False


def test_capabilities_say_why_directml_is_off(api_client, monkeypatch):
    from frameflow.media import gpu_runtime

    monkeypatch.setenv(gpu_runtime.FORCE_CPU_OCR_ENV, "1")
    gpu = api_client.get("/capabilities").json()["gpu"]
    assert gpu["ocr_directml_disabled"] == "FRAMEFLOW_FORCE_CPU_OCR=1 is set"


def test_re_enabling_directml_clears_the_crash_guard(api_client, monkeypatch):
    from frameflow.media import gpu_runtime

    calls = []
    monkeypatch.setattr(gpu_runtime, "reset_directml", lambda: calls.append(1))
    response = api_client.post("/gpu/directml/reset")
    assert response.status_code == 200 and calls == [1]
    assert response.json() is None or "ocr" in response.json()
