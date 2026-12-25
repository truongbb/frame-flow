import json
import re
import shutil
import tomllib
from pathlib import Path

import pytest
from set_version import REPO_ROOT, VERSION_LINES, main, set_version


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name in VERSION_LINES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / name, tmp_path / name)
    return tmp_path


def versions(root: Path) -> dict[str, str]:
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    init = (root / "engine/frameflow/__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__ = "(.+)"', init)
    assert match
    return {
        "tauri": json.loads((root / "apps/desktop/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["version"],
        "pyproject": tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"],
        "lock": next(p["version"] for p in lock["package"] if p["name"] == "frameflow"),
        "engine": match[1],
    }


def test_the_checked_in_versions_agree():
    assert len(set(versions(REPO_ROOT).values())) == 1


def test_a_tag_sets_every_version_and_nothing_else(repo: Path):
    set_version("v0.0.1", repo)  # Any other version, also in a checkout that is already stamped.
    before = {name: (repo / name).read_bytes().splitlines() for name in VERSION_LINES}
    assert set_version("v12.3.45", repo) == "12.3.45"
    assert set(versions(repo).values()) == {"12.3.45"}
    for name, old in before.items():
        new = (repo / name).read_bytes().splitlines()
        assert len(new) == len(old)
        assert sum(a != b for a, b in zip(old, new, strict=True)) == 1, name


@pytest.mark.parametrize("tag", ["main", "v1.2", "v1.2.3.4", "v1.2.3-beta", "v01.2.3", "v1.2.3\n", ""])
def test_a_tag_that_is_not_a_release_version_is_refused(repo: Path, tag: str):
    before = versions(repo)
    with pytest.raises(ValueError, match="MAJOR.MINOR.PATCH"):
        set_version(tag, repo)
    assert versions(repo) == before


def test_a_missing_version_line_changes_no_file(repo: Path):
    (repo / "engine/frameflow/__init__.py").write_text("", encoding="utf-8")
    before = (repo / "pyproject.toml").read_bytes()
    with pytest.raises(ValueError, match="__init__"):
        set_version("v1.2.3", repo)
    assert (repo / "pyproject.toml").read_bytes() == before


def test_the_command_reports_a_bad_tag(capsys: pytest.CaptureFixture[str]):
    assert main(["main"]) == 1
    assert "main" in capsys.readouterr().err
    assert main([]) == 2
