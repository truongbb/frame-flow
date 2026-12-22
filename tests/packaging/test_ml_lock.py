import hashlib
import json

import pytest
from ml_lock import (
    INSTALLED_PER_DOWNLOAD,
    ML_IMPORTS,
    LockSplitError,
    download_estimate,
    ml_manifest,
    parse_requirements,
    sdist_for,
    split_ml_requirements,
    wheel_sizes,
)

T = "aarch64-apple-darwin"
W = "x86_64-pc-windows-msvc"
A, B, C, D = ("a" * 64, "b" * 64, "c" * 64, "d" * 64)


def req(spec: str, *hashes: str, via: str = "frameflow") -> str:
    lines = [spec + " \\"] + [f"    --hash=sha256:{h} \\" for h in hashes]
    lines[-1] = lines[-1].removesuffix(" \\")
    return "\n".join(lines) + f"\n    # via {via}\n"


def test_parse_joins_continuations_and_normalises_names():
    parsed = parse_requirements(req("Rapidocr_ONNXRuntime==1.4.4 ; sys_platform == 'darwin'", A, B))
    r = parsed["rapidocr-onnxruntime"]
    assert (r.version, r.marker, r.hashes) == ("1.4.4", "sys_platform == 'darwin'", frozenset({A, B}))


def test_split_keeps_only_ml_lines_and_rejects_drift():
    base = req("fastapi==0.115.0", A)
    full = base + req("torch==2.15.0", B)
    out = split_ml_requirements(base, full, exclude=(), target=T)
    assert "torch==2.15.0" in out and "fastapi" not in out
    drift = full.replace("fastapi==0.115.0", "fastapi==0.116.0")
    with pytest.raises(LockSplitError, match="fastapi"):
        split_ml_requirements(base, drift, exclude=(), target=T)


def test_split_rejects_hash_drift_and_missing_base_packages():
    base = req("fastapi==0.115.0", A)
    with pytest.raises(LockSplitError, match="fastapi"):
        split_ml_requirements(base, req("fastapi==0.115.0", B), exclude=(), target=T)
    with pytest.raises(LockSplitError, match="fastapi"):
        split_ml_requirements(base, req("torch==2.15.0", B), exclude=(), target=T)


def test_split_compares_markers_by_what_installs_on_the_target():
    # cffi in the real lock: base marker "!= PyPy", full has none; both install on CPython.
    base = req("cffi==2.1.1 ; platform_python_implementation != 'PyPy'", A)
    full = req("cffi==2.1.1", A) + req("torch==2.15.0", B)
    assert "cffi" not in split_ml_requirements(base, full, exclude=(), target=T)
    # Base skips it on this target but the ML set needs it: it must be in the ML lock.
    base = req("pywin32==312 ; sys_platform == 'win32'", C)
    full = req("pywin32==312", C)
    assert "pywin32==312" in split_ml_requirements(base, full, exclude=(), target=T)
    assert "pywin32" not in split_ml_requirements(base, full, exclude=(), target=W)


def test_split_excludes_source_build_packages_and_requires_hashes():
    full = req("encodec==0.1.1", C) + "numpy==2.3.0\n"
    with pytest.raises(LockSplitError, match="numpy"):
        split_ml_requirements("", full, exclude=("encodec",), target=T)
    out = split_ml_requirements("", req("encodec==0.1.1", C) + req("numpy==2.3.0", D), exclude=("encodec",), target=T)
    assert "encodec" not in out and "numpy==2.3.0" in out


def test_split_rejects_cuda_packages_for_target():
    linux_only = req("nvidia-cudnn-cu13==9.0 ; sys_platform == 'linux'", D)
    for target in (T, W):
        assert "nvidia-cudnn-cu13" in split_ml_requirements("", linux_only, exclude=(), target=target)
    with pytest.raises(LockSplitError, match="CUDA"):
        split_ml_requirements("", req("nvidia-cudnn-cu13==9.0", D), exclude=(), target=T)
    win_only = req("nvidia-cudnn-cu13==9.0 ; sys_platform == 'win32'", D)
    assert "nvidia" in split_ml_requirements("", win_only, exclude=(), target=T)
    with pytest.raises(LockSplitError, match="CUDA"):
        split_ml_requirements("", win_only, exclude=(), target=W)


def test_wheel_sizes_keep_only_wheels_installable_on_the_target():
    def wheel(file: str, digest: str, size: int) -> str:
        return f'    {{ url = "https://x/{file}", hash = "sha256:{digest}", size = {size} }},\n'

    lock = (
        '[[package]]\nname = "torch"\nversion = "2.15.0"\n'
        'sdist = { url = "https://x/t.tar.gz", hash = "sha256:' + A + '", size = 5 }\n'
        "wheels = [\n"
        + wheel("torch-2.15.0-cp312-cp312-macosx_11_0_arm64.whl", B, 100)
        + wheel("torch-2.15.0-cp312-cp312-win_amd64.whl", C, 200)
        + wheel("torch-2.15.0-cp312-cp312-manylinux_2_28_x86_64.whl", D, 900)
        + wheel("torch-2.15.0-cp313-cp313-macosx_11_0_arm64.whl", "e" * 64, 800)
        + "]\n"
        '[[package]]\nname = "six"\nversion = "1"\n'
        "wheels = [\n" + wheel("six-1-py2.py3-none-any.whl", "f" * 64, 7) + "]\n"
    )
    assert wheel_sizes(lock, T) == {B: 100, "f" * 64: 7}
    assert wheel_sizes(lock, W) == {C: 200, "f" * 64: 7}


def test_download_estimate_sums_one_wheel_per_requirement():
    lock = req("torch==2.15.0", B, D) + req("six==1", "f" * 64)
    assert download_estimate(lock, {B: 100, "f" * 64: 7}) == 107


def test_manifest_shape_and_lock_id():
    a = ml_manifest(target=T, lock_text="x", wheels={"w.whl": "11"}, download_bytes=10)
    b = ml_manifest(target=T, lock_text="x", wheels={"w.whl": "12"}, download_bytes=10)
    assert a["lock_id"] != b["lock_id"] and len(a["lock_id"]) == 64
    expected = hashlib.sha256(b"x" + b"\0" + json.dumps(sorted({"w.whl": "11"}.items())).encode()).hexdigest()
    assert a == {
        "schema_version": 1,
        "target": T,
        "python_abi": "cp312",
        "lock_id": expected,
        "lock_file": "requirements.lock.txt",
        "wheels": {"w.whl": "11"},
        "imports": list(ML_IMPORTS),
        "download_bytes": 10,
        "installed_bytes": 10 * INSTALLED_PER_DOWNLOAD,
    }


def test_sdist_for_reads_url_and_hash_from_uv_lock():
    lock = (
        '[[package]]\nname = "encodec"\nversion = "0.1.1"\n'
        'sdist = { url = "https://x/encodec-0.1.1.tar.gz", hash = "sha256:' + A + '", size = 5 }\n'
    )
    assert sdist_for(lock, "Encodec", "0.1.1") == ("https://x/encodec-0.1.1.tar.gz", A)
    with pytest.raises(LockSplitError, match="encodec"):
        sdist_for(lock, "encodec", "0.2")
