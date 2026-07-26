from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routes.analytics import router as analytics_router
from app.routes.games import router as games_router
from app.routes.health import router as health_router
from app.routes.players import router as players_router
from app.routes.teams import router as teams_router


app = FastAPI(title="Athena Sports Intelligence API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(teams_router)
app.include_router(players_router)
app.include_router(games_router)
app.include_router(analytics_router)
