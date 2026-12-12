import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.job import JobEvent
from frameflow.errors import SubscriptionClosed
from frameflow.security.session import valid_token

router = APIRouter(tags=["events"])
AUTH_DEADLINE_S = 5.0


class EventAuthenticatedMessage(ApiModel):
    type: str = "authenticated"
    sequence: int


class JobEventMessage(ApiModel):
    type: str = "job_event"
    event: JobEvent


@router.websocket("/events")
async def events(ws: WebSocket) -> None:
    ctx = ws.app.state.context
    origin = ws.headers.get("origin")
    if (origin and origin not in ctx.settings.allowed_origins) or (
        ws.client and ws.client.host not in {"127.0.0.1", "::1"}
    ):
        await ws.close(code=4403)
        return
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=AUTH_DEADLINE_S)
        if first["type"] != "websocket.receive" or first.get("text") is None:
            await ws.close(code=4401)
            return
        raw = first["text"]
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = None
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("token"), str)
            or not valid_token(payload["token"], ctx.settings.api_token)
        ):
            await ws.close(code=4401)
            return
    except TimeoutError:
        await ws.close(code=4408)
        return
    except WebSocketDisconnect:
        return
    subscription = ctx.publisher.subscribe()
    workers: list[asyncio.Task[None]] = []
    try:
        await ws.send_json(
            EventAuthenticatedMessage(sequence=ctx.publisher.last_sequence).model_dump(mode="json")
        )

        async def outgoing() -> None:
            while True:
                event = await subscription.get()
                await ws.send_json(JobEventMessage(event=event).model_dump(mode="json"))

        async def incoming() -> None:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    return

        workers.extend([asyncio.create_task(outgoing()), asyncio.create_task(incoming())])
        done, pending = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            try:
                task.result()
            except SubscriptionClosed:
                await ws.close(code=4409)
            except (WebSocketDisconnect, RuntimeError):
                pass
    except asyncio.CancelledError:
        # ASGI disconnect cancellation is normal; close the subscription without propagating to TestClient.
        pass
    finally:
        for task in workers:
            if not task.done():
                task.cancel()
        subscription.close()
