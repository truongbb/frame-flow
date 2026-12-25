"""Files of the voice library."""

from pathlib import Path

from frameflow.domain.project import Project
from frameflow.domain.voice import Voice
from frameflow.security.paths import normalize_rel_path
from frameflow.services.presets import copy_library_file


def voice_file(app_data_dir: Path, voice: Voice) -> Path:
    return Path(app_data_dir) / normalize_rel_path(voice.rel_path)


def copy_library_voice(app_data_dir: Path, project: Project, voice: Voice) -> tuple[str, str, Path]:
    """Copy a verified library voice into the project as ``assets/<new id><suffix>``.

    Returns ``(artifact_id, rel_path, dest)``; a failed copy leaves no file behind.
    """
    return copy_library_file(
        app_data_dir,
        project,
        rel_path=voice.rel_path,
        size_bytes=voice.size_bytes,
        sha256=voice.sha256,
    )
