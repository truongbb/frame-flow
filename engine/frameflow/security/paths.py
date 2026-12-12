import re
import unicodedata
from pathlib import Path

from frameflow.errors import ArtifactMissing, PathOutsideProject


def normalize_rel_path(rel: str) -> str:
    if (
        not isinstance(rel, str)
        or not rel
        or "\0" in rel
        or rel.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:", rel)
    ):
        raise PathOutsideProject("Invalid relative path")
    rel = unicodedata.normalize("NFC", rel.replace("\\", "/"))
    if any(s in ("", ".", "..") for s in rel.split("/")):
        raise PathOutsideProject("Invalid path component")
    return rel


def resolve_project_path(project_root: Path, rel: str) -> Path:
    rel = normalize_rel_path(rel)
    root = Path(project_root).resolve(strict=True)
    p = root.joinpath(*rel.split("/"))
    ancestor = p
    while not ancestor.exists() and not ancestor.is_symlink():
        ancestor = ancestor.parent
    try:
        resolved = ancestor.resolve(strict=True)
    except (OSError, RuntimeError) as e:
        raise PathOutsideProject("Invalid symlink") from e
    if not resolved.is_relative_to(root):
        raise PathOutsideProject("Path escapes project")
    return p


def resolve_existing_project_file(project_root: Path, rel: str) -> Path:
    p = resolve_project_path(project_root, rel)
    try:
        resolved = p.resolve(strict=True)
    except FileNotFoundError as e:
        raise ArtifactMissing("File missing") from e
    if not resolved.is_relative_to(Path(project_root).resolve(strict=True)):
        raise PathOutsideProject("Path escapes project")
    if not resolved.is_file():
        raise ArtifactMissing("Not a regular file")
    return resolved
