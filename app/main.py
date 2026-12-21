from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routes.auth import router as auth_router
from app.routes.health import router as health_router
from app.routes.ncaa import router as ncaa_router
from app.routes.ncaa_watchlist import router as ncaa_watchlist_router


def create_app() -> FastAPI:
    app = FastAPI(title="Athena Hidden Gems API")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_url],
        allow_credentials=settings.public_accounts_enabled,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(ncaa_router)
    if settings.public_accounts_enabled:
        app.include_router(auth_router)
        app.include_router(ncaa_watchlist_router)
    return app


app = create_app()
