"""Files of the voice library."""

import wave
from pathlib import Path

from frameflow.domain.project import Project
from frameflow.domain.voice import Voice
from frameflow.errors import PathOutsideProject, PresetAssetCorrupt
from frameflow.media.voice_reference import reference_duration_ms
from frameflow.security.paths import normalize_rel_path
from frameflow.services.presets import copy_library_file


def voice_file(app_data_dir: Path, voice: Voice) -> Path:
    return Path(app_data_dir) / normalize_rel_path(voice.rel_path)


VOICE_ROOTS = ("presets", "voices")


def safe_voice_file(app_data_dir: Path, voice: Voice) -> Path | None:
    """The voice's file, only when its ``rel_path`` is well formed and inside ``presets/`` or ``voices/``.

    Returns the resolved path (the file itself may be missing), or ``None`` for a malformed or
    out-of-root ``rel_path`` (traversal, symlink escape). Never raises ``PathOutsideProject``.
    """
    base = Path(app_data_dir)
    try:
        resolved = (base / normalize_rel_path(voice.rel_path)).resolve()
        roots = [(base / root).resolve() for root in VOICE_ROOTS]
    except (PathOutsideProject, OSError, RuntimeError):
        return None
    return resolved if any(resolved.is_relative_to(root) for root in roots) else None


def voice_duration_ms(path: Path) -> int | None:
    """Duration of a stored voice WAV, or ``None`` when the file is missing or unreadable."""
    try:
        return reference_duration_ms(path)
    except (OSError, EOFError, wave.Error):
        return None


def copy_library_voice(app_data_dir: Path, project: Project, voice: Voice) -> tuple[str, str, Path]:
    """Copy a verified library voice into the project as ``assets/<new id><suffix>``.

    Returns ``(artifact_id, rel_path, dest)``; a failed copy leaves no file behind. A row whose
    ``rel_path`` is malformed or outside ``presets/`` and ``voices/`` is a corrupt library entry.
    """
    if safe_voice_file(app_data_dir, voice) is None:
        raise PresetAssetCorrupt("Voice file is outside the voice library")
    return copy_library_file(
        app_data_dir,
        project,
        rel_path=voice.rel_path,
        size_bytes=voice.size_bytes,
        sha256=voice.sha256,
    )
