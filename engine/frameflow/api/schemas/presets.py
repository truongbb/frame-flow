from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.preset import PresetAsset, PresetValue


class PresetUpdate(ApiModel):
    expected_revision: int = Field(ge=1)
    value: PresetValue


class PresetDefaultUpdate(ApiModel):
    is_default: bool


class PresetAssetView(PresetAsset):
    """A library asset as the API shows it.

    ``needs_replacement`` is true for a reference voice whose stored WAV is missing or outside the
    3-15 s limit (plus tolerance): synthesis would refuse it, so the user should upload a new one.
    """

    needs_replacement: bool = False
