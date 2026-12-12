from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.preset import PresetValue


class PresetUpdate(ApiModel):
    expected_revision: int = Field(ge=1)
    value: PresetValue
