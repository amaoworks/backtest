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
