import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.health import router as health_router
from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.db.database import close_pool, get_pool
from app.ml.predict import get_model
from app.repositories.model_repository import ModelVersionRepository

logger = logging.getLogger(__name__)


def _load_and_register_model() -> None:
    """Load the model now (not on the first payment) and record it as the active version."""
    model = get_model()
    if model is None:
        return
    try:
        with get_pool().connection() as conn:
            ModelVersionRepository(conn).register_active(model.metadata)
    except Exception:  # the API can still serve; registration is retried on next start
        logger.exception("Could not register model v%s", model.version)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_pool()  # open the connection pool at startup
    _load_and_register_model()
    yield
    close_pool()  # and close it cleanly on shutdown


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Real-time transaction risk assessment and fraud detection API.",
        lifespan=lifespan,
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
