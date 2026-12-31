"""Settings API for workflow model connections and write-only credentials."""

from fastapi import APIRouter, Response

from frameflow.ai import connections, runtime
from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES, ErrorEnvelope
from frameflow.api.schemas.ai_connections import (
    AIConnectionCreate,
    AIConnectionCredential,
    AIConnectionEnabled,
    AIConnectionsView,
    AIConnectionUpdate,
    AIConnectionView,
    AIModelsDraft,
    AIModelsView,
    Revision,
)

router = APIRouter(
    prefix="/settings/ai-connections",
    tags=["settings"],
    responses=ERROR_RESPONSES | {429: {"model": ErrorEnvelope}, 502: {"model": ErrorEnvelope}},
)


@router.get("")
def list_ai_connections(ctx: ContextDep) -> AIConnectionsView:
    return AIConnectionsView(connections=connections.list_connections(ctx))


@router.post("", status_code=201)
def create_ai_connection(body: AIConnectionCreate, ctx: ContextDep) -> AIConnectionView:
    return connections.create_connection(ctx, body)


@router.post("/models")
def list_draft_ai_models(body: AIModelsDraft) -> AIModelsView:
    """List the models of a connection that is not saved yet; nothing is stored."""
    return AIModelsView(models=runtime.list_draft_models(body))


@router.put("/{connection_id}")
def update_ai_connection(
    connection_id: str, body: AIConnectionUpdate, ctx: ContextDep
) -> AIConnectionView:
    return connections.update_connection(ctx, connection_id, body)


@router.delete("/{connection_id}", status_code=204)
def delete_ai_connection(
    connection_id: str, ctx: ContextDep, expected_revision: Revision | None = None
) -> Response:
    connections.delete_connection(ctx, connection_id, expected_revision)
    return Response(status_code=204)


@router.put("/{connection_id}/enabled")
def put_ai_connection_enabled(
    connection_id: str, body: AIConnectionEnabled, ctx: ContextDep
) -> AIConnectionView:
    """Turn a connection on or off; its revision is unchanged, so runs using it go on."""
    return connections.set_enabled(ctx, connection_id, body.enabled)


@router.put("/{connection_id}/credential")
def put_ai_credential(
    connection_id: str, body: AIConnectionCredential, ctx: ContextDep
) -> AIConnectionView:
    return connections.set_credential(
        ctx, connection_id, body.api_key.get_secret_value(), body.expected_revision
    )


@router.delete("/{connection_id}/credential")
def delete_ai_credential(
    connection_id: str, ctx: ContextDep, expected_revision: Revision | None = None
) -> AIConnectionView:
    return connections.set_credential(ctx, connection_id, None, expected_revision)


@router.post("/{connection_id}/probe")
def probe_ai_connection(connection_id: str, ctx: ContextDep) -> AIConnectionView:
    return runtime.probe_connection(ctx, connection_id)


@router.get("/{connection_id}/models")
def list_ai_models(connection_id: str, ctx: ContextDep) -> AIModelsView:
    return AIModelsView(models=runtime.list_models(ctx, connection_id))
