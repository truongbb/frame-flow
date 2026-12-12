import math
from typing import Annotated, Self
from uuid import UUID, uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt, model_validator

from frameflow.domain.time import parse_utc
from frameflow.security.paths import normalize_rel_path


class DomainModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


def uuid_str(s: str) -> str:
    u = UUID(s)
    if str(u) != s or u.version != 4:
        raise ValueError("Canonical UUID4 required")
    return s


def timestamp(s: str) -> str:
    parse_utc(s)
    return s


UUIDStr = Annotated[str, AfterValidator(uuid_str)]
UtcTimestamp = Annotated[
    str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$"), AfterValidator(timestamp)
]
Ms = Annotated[StrictInt, Field(ge=0)]
PositiveMs = Annotated[StrictInt, Field(gt=0)]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
RelPath = Annotated[str, AfterValidator(normalize_rel_path)]


def new_id() -> str:
    return str(uuid4())


class NormalizedRect(DomainModel):
    x: float
    y: float
    width: float
    height: float

    @model_validator(mode="after")
    def valid(self) -> Self:
        if (
            not all(math.isfinite(v) for v in (self.x, self.y, self.width, self.height))
            or self.x < 0
            or self.y < 0
            or self.width <= 0
            or self.height <= 0
            or self.x + self.width > 1 + 1e-9
            or self.y + self.height > 1 + 1e-9
        ):
            raise ValueError("Rectangle must be finite and contained in frame")
        return self
