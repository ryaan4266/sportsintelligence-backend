from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routes.ai import router as ai_router
from app.routes.analytics import router as analytics_router
from app.routes.auth import router as auth_router
from app.routes.games import router as games_router
from app.routes.health import router as health_router
from app.routes.players import router as players_router
from app.routes.teams import router as teams_router
from app.routes.websocket_routes import router as websocket_router
from app.services.game_centre_service import game_centre_service
from app.services.live_game_service import live_game_service


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    yield
    game_centre_service.close()
    await live_game_service.shutdown()


app = FastAPI(title="Athena Sports Intelligence API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(ai_router)
app.include_router(teams_router)
app.include_router(players_router)
app.include_router(games_router)
app.include_router(analytics_router)
app.include_router(websocket_router)
