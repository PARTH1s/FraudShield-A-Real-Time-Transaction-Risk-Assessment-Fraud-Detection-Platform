from fastapi import APIRouter

from app.api.v1 import alerts, analytics, auth, transactions, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(transactions.router)
api_router.include_router(analytics.router)
api_router.include_router(alerts.router)
