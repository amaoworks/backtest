from collections.abc import Mapping
from typing import Any

from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def validation_message(error: Mapping[str, Any], fallback: str) -> str:
    custom_error = (error.get("ctx") or {}).get("error")
    return str(custom_error) if isinstance(custom_error, ValueError) else fallback


def error_body(
    code: str, message: str, details: dict[str, object] | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {"code": code, "message": message}
    if details:
        payload["details"] = details
    return {"error": payload}


def error_response(
    status: int, code: str, message: str, details: dict[str, object] | None = None
) -> JSONResponse:
    return JSONResponse(error_body(code, message, details), status_code=status)
