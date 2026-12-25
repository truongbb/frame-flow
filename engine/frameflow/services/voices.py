"""Files of the voice library."""

import wave
from pathlib import Path

from frameflow.domain.project import Project
from frameflow.domain.voice import Voice
from frameflow.media.voice_reference import reference_duration_ms
from frameflow.security.paths import normalize_rel_path
from frameflow.services.presets import copy_library_file


def voice_file(app_data_dir: Path, voice: Voice) -> Path:
    return Path(app_data_dir) / normalize_rel_path(voice.rel_path)


def voice_duration_ms(path: Path) -> int | None:
    """Duration of a stored voice WAV, or ``None`` when the file is missing or unreadable."""
    try:
        return reference_duration_ms(path)
    except (OSError, EOFError, wave.Error):
        return None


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
