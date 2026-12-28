"""Pure render core (serialization, geometry, typed FFmpeg plan) and its encoder probe.

M7 imports the names in ``__all__`` from here (R11).
"""

from frameflow.domain.render import SnapshotSegment
from frameflow.domain.segment import segment_content_hash
from frameflow.media.render.encoder import (
    EncoderChoice,
    default_encoder_candidates,
    encoder_args,
    ffmpeg_version,
    missing_render_filters,
    select_encoder,
)
from frameflow.media.render.fonts import (
    BUNDLED_FONTS,
    DEFAULT_FONT_FAMILY,
    BundledFont,
    bundled_face,
    bundled_faces,
    bundled_font_path,
    verify_bundled_face,
    verify_bundled_font,
)
from frameflow.media.render.geometry import RenderGeometry, resolve_render_geometry
from frameflow.media.render.subtitles import (
    ass_color,
    serialize_ass,
    serialize_srt,
    serialize_vtt,
    to_output_ms,
)

RENDERER_VERSION = "2"

__all__ = [
    "BUNDLED_FONTS",
    "DEFAULT_FONT_FAMILY",
    "RENDERER_VERSION",
    "BundledFont",
    "EncoderChoice",
    "RenderGeometry",
    "SnapshotSegment",
    "ass_color",
    "bundled_face",
    "bundled_faces",
    "bundled_font_path",
    "default_encoder_candidates",
    "encoder_args",
    "ffmpeg_version",
    "missing_render_filters",
    "resolve_render_geometry",
    "segment_content_hash",
    "select_encoder",
    "serialize_ass",
    "serialize_srt",
    "serialize_vtt",
    "to_output_ms",
    "verify_bundled_face",
    "verify_bundled_font",
]
