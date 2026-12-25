from typing import Annotated

from pydantic import StringConstraints

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.types import UtcTimestamp, UUIDStr

VoiceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
VoiceTranscript = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class VoiceUpdate(ApiModel):
    name: VoiceName
    transcript: VoiceTranscript


class VoiceView(ApiModel):
    """A library voice as the API shows it.

    ``needs_replacement`` is true when the stored WAV is missing or outside the 3-15 s limit
    (plus tolerance); ``used_by`` lists the names of the presets that point at the voice.
    """

    id: UUIDStr
    name: str
    transcript: str
    sha256: str
    duration_ms: int | None
    needs_replacement: bool
    used_by: list[str]
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
