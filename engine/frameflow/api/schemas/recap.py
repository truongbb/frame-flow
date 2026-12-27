from frameflow.api.schemas.common import ApiModel


class RecapProjectResponse(ApiModel):
    id: str
    project_id: str
    name: str
    language: str
    status: str
    revision: int


class RecapItemResponse(ApiModel):
    id: str
    recap_project_id: str
    ordinal: int
    status: str
    revision: int
