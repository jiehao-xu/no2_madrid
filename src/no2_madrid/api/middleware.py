"""Identificador de petición y logging sin claves ni cadenas de consulta."""

import logging
from time import perf_counter
from uuid import uuid4


LOGGER = logging.getLogger("no2_madrid.api")


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = perf_counter()
        status = 500

        async def send_response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                existing = {key.lower() for key, _ in headers}
                for key, value in [(b"x-request-id", request_id.encode()), (b"x-content-type-options", b"nosniff"),
                                   (b"cache-control", b"no-store")]:
                    if key not in existing:
                        headers.append((key, value))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        finally:
            route = scope.get("route")
            # Las rutas desconocidas no se registran literalmente para evitar log injection.
            path = getattr(route, "path", "unmatched")
            LOGGER.info("request_id=%s method=%s route=%s status=%s duration_ms=%.2f", request_id,
                        scope.get("method"), path, status, (perf_counter()-started)*1000)
