from fastapi import APIRouter

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.common import ApiModel
from frameflow.services.attention import AttentionKind, list_attention

router = APIRouter(tags=["attention"])


class AttentionItemView(ApiModel):
    """One video that waits for a human, and what it waits for."""

    project_id: str
    project_name: str
    source_id: str
    title: str | None
    kind: AttentionKind
    # Changes whenever a new occurrence starts, so a client notifies once per occurrence.
    key: str


class AttentionView(ApiModel):
    items: list[AttentionItemView]


@router.get("/attention", response_model=AttentionView, responses=ERROR_RESPONSES)
def attention(ctx: ContextDep) -> AttentionView:
    return AttentionView(
        items=[
            AttentionItemView(
                project_id=i.project_id,
                project_name=i.project_name,
                source_id=i.source_id,
                title=i.title,
                kind=i.kind,
                key=i.key,
            )
            for i in list_attention(ctx.db.connection())
        ]
    )
