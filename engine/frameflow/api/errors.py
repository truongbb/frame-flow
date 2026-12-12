from contextvars import ContextVar
from typing import Any
from uuid import uuid4

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from frameflow.api.schemas.common import ApiModel
from frameflow.errors import ErrorCode, FrameFlowError

request_id: ContextVar[str] = ContextVar("request_id", default="")


class ErrorEnvelope(ApiModel):
    code: ErrorCode
    message: str
    retryable: bool = False
    field_errors: dict[str, list[str]]
    diagnostic_id: str
    details: dict[str, object] | None = None


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorEnvelope} for code in (401, 403, 404, 409, 422, 500, 503)
}


def error_response(
    status: int,
    code: ErrorCode,
    message: str,
    *,
    retryable: bool = False,
    fields: dict[str, list[str]] | None = None,
    details: dict[str, object] | None = None,
) -> JSONResponse:
    body = ErrorEnvelope(
        code=code,
        message=message,
        retryable=retryable,
        field_errors=fields or {},
        diagnostic_id=request_id.get() or str(uuid4()),
        details=details,
    )
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, FrameFlowError)
    return error_response(
        exc.status_code,
        exc.code,
        exc.message,
        retryable=exc.retryable,
        fields=exc.field_errors,
        details=exc.details,
    )


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    fields: dict[str, list[str]] = {}
    for error in exc.errors():
        fields.setdefault(".".join(str(v) for v in error["loc"]), []).append(error["msg"])
    return error_response(
        422, ErrorCode.VALIDATION_FAILED, "Check the highlighted fields", fields=fields
    )
