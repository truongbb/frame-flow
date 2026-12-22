import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.errors import RuntimeInstallFailed
from frameflow.jobs.handlers import JobCancelled
from frameflow.ml_runtime import loader, smoke
from frameflow.ml_runtime.handler import (
    RuntimeInstallHandler,
    active_runtime_install_job,
    enqueue_runtime_install,
)
from frameflow.ml_runtime.install import install_runtime
from frameflow.ml_runtime.layout import RuntimeStore, load_bundled_ml, verify_generation
from frameflow.ml_runtime.loader import load_ml_runtime

LOCK = "c" * 64
NOW = "2026-12-22T00:00:00.000Z"


def make_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "resources/runtime/ml"
    (bundle / "wheels").mkdir(parents=True)
    (bundle / "wheels/encodec-0.1.1-py3-none-any.whl").write_bytes(b"w")
    wheel_sha = hashlib.sha256(b"w").hexdigest()
    (bundle / "requirements.lock.txt").write_text("torch==2.15.0 \\\n    --hash=sha256:" + "d" * 64 + "\n")
    (bundle / "manifest.json").write_text(json.dumps({
        "schema_version": 1, "target": "aarch64-apple-darwin", "python_abi": "cp312", "lock_id": LOCK,
        "lock_file": "requirements.lock.txt", "wheels": {"encodec-0.1.1-py3-none-any.whl": wheel_sha},
        "imports": ["torch"], "download_bytes": 100, "installed_bytes": 300,
    }))
    return bundle


class FakeRunner:
    def __init__(self, *, uv_rc: int = 0, smoke_rc: int = 0, raise_on_uv: BaseException | None = None):
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.uv_rc, self.smoke_rc, self.raise_on_uv = uv_rc, smoke_rc, raise_on_uv

    def __call__(self, argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
        self.calls.append((argv, env))
        if "frameflow.ml_runtime.smoke" in argv:
            return subprocess.CompletedProcess(argv, self.smoke_rc, b"", b"smoke says no")
        target = Path(argv[argv.index("--target") + 1])
        if self.raise_on_uv is not None:
            (target / "torch").mkdir(parents=True, exist_ok=True)  # partial download
            raise self.raise_on_uv
        if "-r" in argv:
            # setuptools ships this hook; FrameFlow never processes .pth files.
            (target / "distutils-precedence.pth").parent.mkdir(parents=True, exist_ok=True)
            (target / "distutils-precedence.pth").write_text("import os; ...\n")
            (target / "torch").mkdir(parents=True, exist_ok=True)
            (target / "torch/__init__.py").write_text("x = 1\n")
            (target / "torch-2.15.0.dist-info").mkdir(exist_ok=True)
            (target / "torch-2.15.0.dist-info/METADATA").write_text("Metadata-Version: 2.1\nName: torch\nVersion: 2.15.0\n")
        else:
            (target / "encodec-0.1.1.dist-info").mkdir(parents=True, exist_ok=True)
            (target / "encodec-0.1.1.dist-info/METADATA").write_text("Name: encodec\nVersion: 0.1.1\n")
        return subprocess.CompletedProcess(argv, self.uv_rc, b"", b"uv says no")


def run_install(tmp_path, runner, *, free=10**12, sign=None, progress=None):
    bundle = load_bundled_ml(make_bundle(tmp_path))
    store = RuntimeStore(tmp_path / "root")
    pointer = install_runtime(
        bundle, store, python=Path("/py"), uv=Path("/uv"), run=runner,
        progress=progress or (lambda f, m: None), sign=sign, free_bytes=lambda p: free, clock=lambda: NOW,
    )
    return bundle, store, pointer


@pytest.fixture(autouse=True)
def clean_loader_state(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(loader, "_DLL_HANDLES", [])
    monkeypatch.setattr(loader, "LOAD_RESULT", loader.LoadResult("not_needed", None, None, None, None))


def test_install_writes_inventory_then_pointer_and_loads_after_restart(tmp_path):
    steps = []
    bundle, store, pointer = run_install(tmp_path, FakeRunner(), progress=lambda f, m: steps.append((f, m)))
    assert pointer == store.read_pointer()
    assert (pointer.lock_id, pointer.packages, pointer.installed_at) == (LOCK, {"torch": "2.15.0", "encodec": "0.1.1"}, NOW)
    assert verify_generation(store, pointer) is None
    assert [f for f, _ in steps] == sorted(f for f, _ in steps) and steps[-1][0] < 1
    assert load_ml_runtime(bundle.bundle_dir, store.root).state == "loaded"


def test_insufficient_disk_fails_before_running_uv(tmp_path):
    runner = FakeRunner()
    with pytest.raises(RuntimeInstallFailed, match="disk space"):
        run_install(tmp_path, runner, free=int((300 + 100) * 1.2) - 1)
    assert runner.calls == []


def test_uv_failure_leaves_pointer_and_removes_generation(tmp_path):
    with pytest.raises(RuntimeInstallFailed, match="uv says no"):
        run_install(tmp_path, FakeRunner(uv_rc=2))
    store = RuntimeStore(tmp_path / "root")
    assert store.read_pointer() is None
    assert not any(store.generations_dir.iterdir())


def test_cancel_mid_uv_keeps_previous_install(tmp_path):
    _, store, first = run_install(tmp_path / "a", FakeRunner())
    bundle = load_bundled_ml(tmp_path / "a/resources/runtime/ml")
    with pytest.raises(JobCancelled):
        install_runtime(
            bundle, store, python=Path("/py"), uv=Path("/uv"), run=FakeRunner(raise_on_uv=JobCancelled()),
            progress=lambda f, m: None, sign=None, free_bytes=lambda p: 10**12, clock=lambda: NOW,
        )
    assert store.read_pointer() == first
    assert [p.name for p in store.generations_dir.iterdir()] == [first.generation]


def test_smoke_failure_is_not_activated(tmp_path):
    with pytest.raises(RuntimeInstallFailed, match="smoke says no"):
        run_install(tmp_path, FakeRunner(smoke_rc=1))
    assert RuntimeStore(tmp_path / "root").read_pointer() is None


def test_uv_env_scrubbed_and_flags_exact(tmp_path, monkeypatch):
    monkeypatch.setenv("UV_INDEX_URL", "https://evil.example/simple")
    monkeypatch.setenv("UV_CONSTRAINT", "/tmp/c.txt")
    runner = FakeRunner()
    bundle, store, pointer = run_install(tmp_path, runner)
    lock_call, wheel_call, smoke_call = (argv for argv, _ in runner.calls)
    site = str(store.generation_path(pointer) / "site-packages")
    assert lock_call == ["/uv", "pip", "install", "--python", "/py", "--target", site, "--require-hashes",
                         "--no-deps", "--only-binary", ":all:", "--no-cache", "--no-config", "-r", str(bundle.lock_path)]
    assert wheel_call == ["/uv", "pip", "install", "--python", "/py", "--target", site, "--no-index",
                          "--no-deps", "--no-cache", "--no-config", *map(str, bundle.wheel_paths)]
    assert smoke_call == ["/py", "-I", "-B", "-X", "utf8", "-m", "frameflow.ml_runtime.smoke", site, '["torch"]']
    for _, env in runner.calls:
        assert not any(k.startswith("UV_") and k not in ("UV_PYTHON_DOWNLOADS", "UV_HTTP_TIMEOUT") for k in env)
        assert (env["UV_PYTHON_DOWNLOADS"], env["UV_HTTP_TIMEOUT"]) == ("never", "300")


def test_signing_runs_on_the_generation_before_smoke(tmp_path):
    order = []
    runner = FakeRunner()
    original = runner.__call__

    def tracking(argv, env):
        order.append("smoke" if "frameflow.ml_runtime.smoke" in argv else "uv")
        return original(argv, env)

    signed = []
    run_install(tmp_path, tracking, sign=lambda root: (order.append("sign"), signed.append(root))[1] or [])
    assert order == ["uv", "uv", "sign", "smoke"] and signed[0].name.startswith(LOCK[:16])


def test_signing_failure_fails_install(tmp_path):
    def sign(root):
        raise subprocess.CalledProcessError(1, ["codesign"])

    with pytest.raises(RuntimeInstallFailed, match="sign"):
        run_install(tmp_path, FakeRunner(), sign=sign)
    assert RuntimeStore(tmp_path / "root").read_pointer() is None


def test_smoke_imports_listed_modules_and_rejects_pth(tmp_path, monkeypatch):
    site = tmp_path / "site"
    (site / "fakepkg").mkdir(parents=True)
    (site / "fakepkg/__init__.py").write_text("VALUE = 1\n")
    assert smoke.main([str(site), '["fakepkg"]']) == 0
    assert smoke.main([str(site), '["missing_pkg_xyz"]']) == 1
    (site / "x.pth").write_text("import os")
    assert smoke.main([str(site), '["fakepkg"]']) == 1


def test_enqueue_is_idempotent(app_db, tmp_path):
    bundle = load_bundled_ml(make_bundle(tmp_path))
    with app_db.transaction() as tx:
        first = enqueue_runtime_install(tx, bundle)
    with app_db.transaction() as tx:
        second = enqueue_runtime_install(tx, bundle)
    assert first.id == second.id and first.kind == "runtime_install" and first.project_id is None
    assert active_runtime_install_job(app_db.connection()).id == first.id


def test_handler_fails_cleanly_without_bundle():
    ctx = SimpleNamespace(job=SimpleNamespace(id="j"), progress=lambda f, m: None)
    with pytest.raises(RuntimeInstallFailed, match="does not need"):
        RuntimeInstallHandler(lambda: None)(ctx)


def test_handler_runs_install_through_the_job_context(tmp_path, monkeypatch):
    bundle = load_bundled_ml(make_bundle(tmp_path))
    store = RuntimeStore(tmp_path / "root")
    runner = FakeRunner()
    tools = tmp_path / "tools"
    monkeypatch.setenv("FRAMEFLOW_BUNDLED_TOOLS_DIR", str(tools))
    monkeypatch.setattr("frameflow.ml_runtime.handler.shutil.disk_usage", lambda p: SimpleNamespace(free=10**12))
    ctx = SimpleNamespace(
        job=SimpleNamespace(id="j"),
        progress=lambda f, m: None,
        run_subprocess=lambda argv, *, timeout_s=None, env=None, on_output_line=None: runner(argv, env),
    )
    outcome = RuntimeInstallHandler(lambda: (bundle, store), sign=None)(ctx)
    assert outcome.state == "completed" and store.read_pointer() is not None
    uv = "uv.exe" if sys.platform == "win32" else "uv"
    assert runner.calls[0][0][0] == str(tools / uv) and runner.calls[0][0][4] == sys.executable


def test_top_level_pth_hooks_are_removed_before_smoke_and_inventory(tmp_path):
    bundle, store, pointer = run_install(tmp_path, FakeRunner())
    site = store.generation_path(pointer) / "site-packages"
    assert not list(site.rglob("*.pth"))
    assert load_ml_runtime(bundle.bundle_dir, store.root).state == "loaded"


def test_tampered_bundled_wheel_fails_before_uv_runs(tmp_path):
    bundle = load_bundled_ml(make_bundle(tmp_path))
    (bundle.bundle_dir / "wheels/encodec-0.1.1-py3-none-any.whl").write_bytes(b"tampered")
    runner = FakeRunner()
    with pytest.raises(RuntimeInstallFailed, match="encodec"):
        install_runtime(
            bundle, RuntimeStore(tmp_path / "root"), python=Path("/py"), uv=Path("/uv"), run=runner,
            progress=lambda f, m: None, sign=None, free_bytes=lambda p: 10**12, clock=lambda: NOW,
        )
    assert runner.calls == []


def test_concurrent_install_is_refused(tmp_path):
    bundle = load_bundled_ml(make_bundle(tmp_path))
    store = RuntimeStore(tmp_path / "root")
    with store.install_lock(), pytest.raises(RuntimeInstallFailed, match="already"):
        install_runtime(
            bundle, RuntimeStore(tmp_path / "root"), python=Path("/py"), uv=Path("/uv"), run=FakeRunner(),
            progress=lambda f, m: None, sign=None, free_bytes=lambda p: 10**12, clock=lambda: NOW,
        )
