from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """TRD §5.5 에러 형식: {"error": {"code", "message"}}"""

    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": exc.code, "message": exc.message}},
        status_code=exc.status,
        headers=exc.headers,
    )
