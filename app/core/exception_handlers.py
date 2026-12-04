import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.exceptions import (
    ErrorDetail,
    SaratealError,
    ValidationError,
)


logger = logging.getLogger(__name__)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(SaratealError)
    async def handle_sarateal_error(
        request: Request,
        exc: SaratealError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_response(),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        details: list[ErrorDetail] = []

        for error in exc.errors():
            location = error.get("loc", [])
            field = ".".join(str(part) for part in location if part != "body")

            details.append(
                ErrorDetail(
                    field=field or None,
                    message=str(error.get("msg", "Invalid value.")),
                    value=error.get("input"),
                )
            )

        validation_error = ValidationError(
            message="Request validation failed.",
            details=details,
            context={
                "path": str(request.url.path),
                "method": request.method,
            },
        )

        return JSONResponse(
            status_code=validation_error.status_code,
            content=validation_error.to_response(),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        # The caller only gets a generic message; the cause goes to the logs.
        logger.error(
            "Unhandled error on %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
        )

        internal_error = SaratealError(
            message="An unexpected internal error occurred.",
            context={
                "path": str(request.url.path),
                "method": request.method,
                "error_type": exc.__class__.__name__,
            },
        )

        return JSONResponse(
            status_code=internal_error.status_code,
            content=internal_error.to_response(),
        )