"""Pure render core (serialization, geometry, typed FFmpeg plan) and its encoder probe."""

from frameflow.media.render.encoder import (
    EncoderChoice,
    default_encoder_candidates,
    encoder_args,
    ffmpeg_version,
    select_encoder,
)

RENDERER_VERSION = "1"

__all__ = [
    "RENDERER_VERSION",
    "EncoderChoice",
    "default_encoder_candidates",
    "encoder_args",
    "ffmpeg_version",
    "select_encoder",
]
