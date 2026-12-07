import logging

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from no2_madrid.api.exceptions import APIError


LOGGER = logging.getLogger("no2_madrid.api")


def error_response(request, status, code, message, headers=None):
    request_id = getattr(request.state, "request_id", "unknown")
    return JSONResponse(status_code=status, content={"code": code, "message": message, "request_id": request_id},
                        headers={"X-Request-ID": request_id, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", **(headers or {})})


async def api_error_handler(request, error: APIError):
    headers = {"WWW-Authenticate": "APIKey"} if error.status_code == 401 else None
    if error.status_code >= 500:
        LOGGER.warning("dependency_unavailable request_id=%s code=%s", getattr(request.state, "request_id", "unknown"), error.code)
    return error_response(request, error.status_code, error.code, str(error), headers)


async def validation_error_handler(request, error: RequestValidationError):
    # No devolver entradas recibidas: pueden incluir tokens u otros datos privados.
    fields = sorted({".".join(str(item) for item in entry["loc"]) for entry in error.errors()})
    return error_response(request, 422, "validation_error", "Parámetros no válidos: " + ", ".join(fields))


async def http_error_handler(request, error: HTTPException):
    return error_response(request, error.status_code, "http_error", str(error.detail), error.headers)


async def unexpected_error_handler(request, error: Exception):
    LOGGER.error("request_failed request_id=%s", getattr(request.state, "request_id", "unknown"), exc_info=error)
    return error_response(request, 500, "internal_error", "No se pudo completar la petición")
