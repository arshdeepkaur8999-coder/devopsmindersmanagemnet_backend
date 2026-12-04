import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import request_id_var

log = logging.getLogger(__name__)


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ):
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or []
        self.headers = headers
        super().__init__(message)


def unauthorized(code: str = "UNAUTHORIZED", message: str = "Authentication required.") -> AppError:
    return AppError(code, message, 401, headers={"WWW-Authenticate": "Bearer"})


def forbidden(message: str = "You do not have permission to do this.", code: str = "FORBIDDEN") -> AppError:
    return AppError(code, message, 403)


def not_found(message: str = "Resource not found.", code: str = "NOT_FOUND") -> AppError:
    return AppError(code, message, 404)


def conflict(message: str, code: str = "CONFLICT") -> AppError:
    return AppError(code, message, 409)


def _envelope(code: str, message: str, details: list | None = None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or [],
            "request_id": request_id_var.get(),
        }
    }


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(
            _envelope(exc.code, exc.message, exc.details), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        details = [
            {
                "field": ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path", "header")),
                "issue": e["msg"],
            }
            for e in exc.errors()
        ]
        return JSONResponse(
            _envelope("VALIDATION_ERROR", "The request contains invalid fields.", details), status_code=422
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 401: "UNAUTHORIZED", 403: "FORBIDDEN"}.get(
            exc.status_code, "HTTP_ERROR"
        )
        return JSONResponse(_envelope(code, str(exc.detail)), status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        log.exception("unhandled error", extra={"error_type": type(exc).__name__})
        return JSONResponse(_envelope("INTERNAL_ERROR", "An unexpected error occurred."), status_code=500)
