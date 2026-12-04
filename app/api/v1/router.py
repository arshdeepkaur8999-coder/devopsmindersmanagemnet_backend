from fastapi import APIRouter

from app.api.v1.endpoints import auth, brand, calendar, content, dashboard, integrations, leads, research, webhooks, workspaces

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(workspaces.router)
api_router.include_router(dashboard.router)
api_router.include_router(content.router)
api_router.include_router(brand.router)
api_router.include_router(calendar.router)
api_router.include_router(leads.router)
api_router.include_router(research.router)
api_router.include_router(integrations.router)
api_router.include_router(webhooks.router)
