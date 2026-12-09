"""Factory ASGI: servir resultados no inicia el scheduler ni reentrena modelos."""

from contextlib import asynccontextmanager
import asyncio
from contextlib import suppress
import logging

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.utils import get_openapi
from fastapi.responses import RedirectResponse
from pathlib import Path
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from no2_madrid.api.config import Settings
from no2_madrid.api.exception_handlers import api_error_handler, validation_error_handler, http_error_handler, unexpected_error_handler
from no2_madrid.api.exceptions import APIError
from no2_madrid.api.middleware import RequestContextMiddleware
from no2_madrid.api.routers import health, forecast, observations, pipeline, dashboard, simulation
from no2_madrid.api.schemas.error import ErrorResponse


def create_app(settings: Settings | None = None):
    settings = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(app):
        logger = logging.getLogger("no2_madrid.api")
        if not logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
            logger.addHandler(handler)
        logger.setLevel(settings.log_level)
        logger.propagate = False
        logger.info("api_started environment=%s authentication=%s", settings.environment,
                    not settings.public_access and settings.api_key is not None)
        task = None
        if settings.update_channel is not None:
            from no2_madrid.delivery.channel import SnapshotChannel, follow_channel
            channel = SnapshotChannel(settings.processed_dir, settings.update_channel)
            task = asyncio.create_task(follow_channel(app, channel))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            logger.info("api_stopped")

    app = FastAPI(title="Madrid Air API", description="Consulta de predicciones reales de NO₂ para el instante situado a 24 horas.",
                  version="1.0.0", lifespan=lifespan,
                  docs_url="/docs" if settings.docs_enabled else None, redoc_url=None,
                  openapi_url="/openapi.json" if settings.docs_enabled else None,
                  responses={code: {"model": ErrorResponse} for code in [401, 404, 422, 500, 503]})
    app.state.settings = settings
    def openapi_schema():
        if app.openapi_schema is None:
            schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
            if settings.public_access:
                for path in schema["paths"].values():
                    for operation in path.values():
                        if isinstance(operation, dict):
                            operation.pop("security", None)
                schema.get("components", {}).pop("securitySchemes", None)
            app.openapi_schema = schema
        return app.openapi_schema
    app.openapi = openapi_schema
    app.add_exception_handler(APIError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(HTTPException, http_error_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                           allow_methods=["GET", "POST"], allow_headers=["X-API-Key", "Content-Type"], expose_headers=["X-Request-ID"])
    app.add_middleware(RequestContextMiddleware)

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/dashboard")

    @app.get("/api", tags=["General"])
    def api_info():
        return {"name": "Madrid Air API", "version": "1.0.0", "horizon_hours": 24,
                "docs": "/docs" if settings.docs_enabled else None, "dashboard": "/dashboard"}

    for router in [health.router, forecast.router, observations.router, pipeline.router, dashboard.router, simulation.router]:
        app.include_router(router)
    app.mount("/assets", StaticFiles(directory=Path(__file__).parent / "static"), name="dashboard-assets")
    return app


app = create_app()
