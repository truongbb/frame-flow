import json
import sys
from pathlib import Path

import pytest
from frameflow.ml_runtime import loader
from frameflow.ml_runtime.layout import (
    ActivePointer,
    RuntimeStore,
    load_bundled_ml,
    verify_generation,
)
from frameflow.ml_runtime.loader import load_ml_runtime

LOCK = "a" * 64
OTHER = "b" * 64


def make_bundle(tmp_path: Path, lock_id: str = LOCK) -> Path:
    bundle = tmp_path / "resources/runtime/ml"
    bundle.mkdir(parents=True)
    (bundle / "requirements.lock.txt").write_text("")
    (bundle / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "target": "aarch64-apple-darwin",
                "python_abi": "cp312",
                "lock_id": lock_id,
                "lock_file": "requirements.lock.txt",
                "wheels": {},
                "imports": ["torch"],
                "download_bytes": 10,
                "installed_bytes": 30,
            }
        )
    )
    return bundle


def install(store: RuntimeStore, lock_id: str = LOCK, files: dict[str, bytes] | None = None) -> Path:
    generation = store.new_generation(lock_id)
    for rel, data in (files or {"torch/__init__.py": b"x = 1\n", "torch/lib/libtorch.dylib": b"\xcf\xfa"}).items():
        path = generation / "site-packages" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    digest = store.write_inventory(generation)
    store.activate(
        ActivePointer(
            schema_version=1,
            lock_id=lock_id,
            generation=generation.name,
            inventory_sha256=digest,
            packages={"torch": "2.15.0"},
            installed_at="2026-12-22T00:00:00.000Z",
        )
    )
    return generation


@pytest.fixture(autouse=True)
def clean_loader_state(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(loader, "_DLL_HANDLES", [])
    monkeypatch.setattr(loader, "LOAD_RESULT", loader.LoadResult("not_needed", None, None, None, None))
    monkeypatch.setattr(loader, "IMPORT_FAILURE", None)


def test_no_bundle_is_not_needed(tmp_path):
    before = list(sys.path)
    result = load_ml_runtime(tmp_path / "missing", tmp_path / "root")
    assert (result.state, result.bundle, result.store) == ("not_needed", None, None)
    assert sys.path == before and loader.LOAD_RESULT is result


def test_missing_when_no_pointer_still_exposes_bundle_and_store(tmp_path):
    result = load_ml_runtime(make_bundle(tmp_path), tmp_path / "root")
    assert result.state == "missing"
    assert result.bundle is not None and result.bundle.lock_id == LOCK
    assert result.store is not None and result.store.root == tmp_path / "root"


def test_loaded_appends_site_packages_last(tmp_path):
    bundle = make_bundle(tmp_path)
    generation = install(RuntimeStore(tmp_path / "root"))
    result = load_ml_runtime(bundle, tmp_path / "root")
    assert result.state == "loaded" and result.pointer is not None
    assert sys.path[-1] == str(generation / "site-packages")


def test_mismatch_when_pointer_names_other_lock(tmp_path):
    bundle = make_bundle(tmp_path)
    install(RuntimeStore(tmp_path / "root"), lock_id=OTHER)
    before = list(sys.path)
    result = load_ml_runtime(bundle, tmp_path / "root")
    assert result.state == "mismatch" and sys.path == before


@pytest.mark.parametrize(
    "tamper",
    [
        lambda g: (g / "site-packages/torch/__init__.py").unlink(),
        lambda g: (g / "site-packages/torch/__init__.py").write_bytes(b"x"),
        lambda g: (g / "site-packages/torch/evil.so").write_bytes(b"x"),
        lambda g: (g / "site-packages/evil.pth").write_text("import os"),
        lambda g: (g / "inventory.json").write_text(
            (g / "inventory.json").read_text().replace('"size": 6', '"size": 1')
        ),
    ],
    ids=["deleted", "truncated", "extra-native", "pth", "tampered-inventory"],
)
def test_damaged_install_is_not_loaded(tmp_path, tamper):
    bundle = make_bundle(tmp_path)
    store = RuntimeStore(tmp_path / "root")
    generation = install(store)
    tamper(generation)
    before = list(sys.path)
    result = load_ml_runtime(bundle, tmp_path / "root")
    assert result.state == "damaged" and result.reason
    assert sys.path == before
    assert verify_generation(store, store.read_pointer()) == result.reason


def test_inventory_rejects_escaping_and_duplicate_paths(tmp_path):
    store = RuntimeStore(tmp_path / "root")
    generation = install(store)
    inventory = json.loads((generation / "inventory.json").read_text())
    inventory["files"].append(dict(inventory["files"][0]))
    text = json.dumps(inventory)
    (generation / "inventory.json").write_text(text)
    import hashlib

    pointer = store.read_pointer().model_copy(update={"inventory_sha256": hashlib.sha256(text.encode()).hexdigest()})
    assert "duplicate" in verify_generation(store, pointer)
    inventory["files"][-1]["path"] = "../outside.py"
    text = json.dumps(inventory)
    (generation / "inventory.json").write_text(text)
    pointer = pointer.model_copy(update={"inventory_sha256": hashlib.sha256(text.encode()).hexdigest()})
    assert "invalid path" in verify_generation(store, pointer)


def test_gc_removes_unpointed_generations_and_staging(tmp_path):
    store = RuntimeStore(tmp_path / "root")
    old = install(store)
    current = install(store)
    half = store.new_generation(LOCK)
    (store.root / ".staging-x").mkdir()
    removed = store.collect_garbage()
    assert sorted(removed) == sorted([old, half, store.root / ".staging-x"])
    assert current.is_dir() and not old.exists()


def test_new_generation_never_reuses_names(tmp_path):
    store = RuntimeStore(tmp_path / "root")
    first = store.new_generation(LOCK)
    second = store.new_generation(LOCK)
    assert (first.name, second.name) == (f"{LOCK[:16]}-1", f"{LOCK[:16]}-2")


def test_pointer_written_atomically_and_readable(tmp_path):
    store = RuntimeStore(tmp_path / "root")
    install(store)
    assert store.read_pointer().lock_id == LOCK
    assert not list(store.root.glob("*.tmp"))
    store.pointer_path.write_text("{not json")
    assert store.read_pointer() is None


def test_invalid_bundle_manifest_raises(tmp_path):
    bundle = make_bundle(tmp_path)
    (bundle / "manifest.json").write_text('{"schema_version": 2}')
    with pytest.raises(ValueError):
        load_bundled_ml(bundle)


def test_dll_handles_retained_on_windows(tmp_path, monkeypatch):
    bundle = make_bundle(tmp_path)
    install(
        RuntimeStore(tmp_path / "root"),
        files={"torch/lib/c10.dll": b"d", "ctranslate2/__init__.py": b"", "onnxruntime/capi/x.pyd": b"p"},
    )
    added: list[str] = []

    def add_dll_directory(path: str) -> object:
        added.append(path)
        return object()

    monkeypatch.setattr(loader.platform, "system", lambda: "Windows")
    monkeypatch.setattr(loader.os, "add_dll_directory", add_dll_directory, raising=False)
    result = load_ml_runtime(bundle, tmp_path / "root")
    assert result.state == "loaded"
    site = Path(sys.path[-1])
    assert added == [str(site / "torch/lib"), str(site / "ctranslate2"), str(site / "onnxruntime/capi")]
    assert len(loader._DLL_HANDLES) == 3


def test_import_failure_only_reported_when_loaded(tmp_path):
    loader.report_import_failure("ocr")
    assert loader.IMPORT_FAILURE is None
    bundle = make_bundle(tmp_path)
    install(RuntimeStore(tmp_path / "root"))
    load_ml_runtime(bundle, tmp_path / "root")
    loader.report_import_failure("ocr")
    assert loader.IMPORT_FAILURE == "ocr"


def test_gc_skips_while_an_install_holds_the_store_lock(tmp_path):
    store = RuntimeStore(tmp_path / "root")
    install(store)
    with store.install_lock():
        in_progress = store.new_generation(LOCK)
        other = RuntimeStore(tmp_path / "root")  # e.g. a CLI status process
        assert other.collect_garbage() == []
        assert in_progress.is_dir()
    assert in_progress in store.collect_garbage()


def test_install_lock_is_exclusive(tmp_path):
    from frameflow.ml_runtime.layout import StoreBusy

    store = RuntimeStore(tmp_path / "root")
    other = RuntimeStore(tmp_path / "root")
    with store.install_lock(), pytest.raises(StoreBusy), other.install_lock():
        pass


@pytest.mark.parametrize("field,value", [
    ("lock_file", "../evil.txt"),
    ("lock_file", "sub/lock.txt"),
    ("wheels", {"../x-1-py3-none-any.whl": "e" * 64}),
    ("wheels", {"x.whl": "not-a-hash"}),
    ("wheels", {"x.tar.gz": "e" * 64}),
])
def test_bundle_manifest_rejects_unsafe_paths_and_hashes(tmp_path, field, value):
    bundle = make_bundle(tmp_path)
    data = json.loads((bundle / "manifest.json").read_text())
    data[field] = value
    (bundle / "manifest.json").write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_bundled_ml(bundle)
