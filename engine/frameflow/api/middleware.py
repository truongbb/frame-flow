import logging
from uuid import uuid4

logger = logging.getLogger(__name__)

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from frameflow.api.errors import error_response, request_id
from frameflow.errors import ErrorCode
from frameflow.security.session import valid_token


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        value = str(uuid4())
        context = request_id.set(value)

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"x-request-id", value.encode())
                ]
            await send(message)

        try:
            await self.app(scope, receive, wrapped)
        finally:
            request_id.reset(context)


class OriginGuardMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: tuple[str, ...]) -> None:
        self.app = app
        self.origins = allowed_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            origin = headers.get(b"origin", b"").decode()
            peer = scope.get("client")
            if (origin and origin not in self.origins) or (
                peer and peer[0] not in {"127.0.0.1", "::1"}
            ):
                await error_response(
                    403, ErrorCode.ORIGIN_NOT_ALLOWED, "Request origin is not allowed"
                )(scope, receive, send)
                return
        await self.app(scope, receive, send)


class TokenAuthMiddleware:
    ticket_paths: frozenset[str] = frozenset()

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] not in self.ticket_paths:
            value = dict(scope.get("headers", [])).get(b"authorization", b"").decode()
            if not valid_token(value, "Bearer " + self.token):
                await error_response(401, ErrorCode.UNAUTHORIZED, "Authentication required")(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)


class ErrorBoundaryMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def wrapped(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, wrapped)
        except Exception:
            logger.exception("Unhandled request error diagnostic_id=%s", request_id.get())
            if started:
                raise
            await error_response(500, ErrorCode.INTERNAL_ERROR, "Unexpected error")(
                scope, receive, send
            )
