import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from update_manifest import create_manifest


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    for name in ["FrameFlow-v1.2.3-windows-x64-setup.exe", "FrameFlow.app.tar.gz"]:
        (tmp_path / name).write_bytes(b"package")
        (tmp_path / f"{name}.sig").write_text(f"signature-for-{name}\n", encoding="utf-8")
    return tmp_path


def test_feed_identifies_both_signed_packages_and_release_notes(assets: Path):
    feed = create_manifest(assets, "v1.2.3", "truongbb/frame-flow", "Fixed updates\nSecond line")
    assert feed["version"] == "1.2.3"
    assert feed["notes"] == "Fixed updates\nSecond line"
    assert datetime.fromisoformat(feed["pub_date"]).tzinfo is not None
    assert feed["platforms"] == {
        "windows-x86_64": {
            "url": "https://github.com/truongbb/frame-flow/releases/download/v1.2.3/FrameFlow-v1.2.3-windows-x64-setup.exe",
            "signature": "signature-for-FrameFlow-v1.2.3-windows-x64-setup.exe",
        },
        "darwin-aarch64": {
            "url": "https://github.com/truongbb/frame-flow/releases/download/v1.2.3/FrameFlow.app.tar.gz",
            "signature": "signature-for-FrameFlow.app.tar.gz",
        },
    }


@pytest.mark.parametrize("name", ["FrameFlow.app.tar.gz", "FrameFlow.app.tar.gz.sig"])
def test_incomplete_release_is_refused(assets: Path, name: str):
    (assets / name).unlink()
    with pytest.raises((ValueError, FileNotFoundError)):
        create_manifest(assets, "v1.2.3", "truongbb/frame-flow")


def test_duplicate_packages_and_empty_signatures_are_refused(assets: Path):
    duplicate = assets / "old.app.tar.gz"
    duplicate.write_bytes(b"old")
    with pytest.raises(ValueError, match="Expected one darwin-aarch64"):
        create_manifest(assets, "v1.2.3", "truongbb/frame-flow")
    duplicate.unlink()
    (assets / "FrameFlow.app.tar.gz.sig").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="Empty signature"):
        create_manifest(assets, "v1.2.3", "truongbb/frame-flow")


def test_publish_command_runs_from_asset_directory(assets: Path):
    script = Path(__file__).resolve().parents[2] / "packaging/scripts/update_manifest.py"
    subprocess.run([sys.executable, str(script), "--assets", ".", "--tag", "v1.2.3", "--repository", "truongbb/frame-flow"], cwd=assets, check=True)
    assert json.loads((assets / "latest.json").read_text(encoding="utf-8"))["version"] == "1.2.3"
