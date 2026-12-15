from typing import Any

from fastapi import APIRouter

from app.api.dependencies import CurrentUser, DbConn
from app.core.exceptions import NotFoundError
from app.repositories.model_repository import ModelVersionRepository

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/model-performance")
def model_performance(_: CurrentUser, db: DbConn) -> dict[str, Any]:
    """The active model: its offline test metrics and how it is deciding in production."""
    repo = ModelVersionRepository(db)
    active = repo.get_active()
    if active is None:
        raise NotFoundError("No model is active")
    return {
        **active,
        "live_decisions": repo.live_decisions(active["version"]),
        "note": "Offline metrics come from synthetic data; see docs/model-card.md.",
    }
