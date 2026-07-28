from fastapi import APIRouter

from app.schemas import GameAnalysisRequest, GameAnalysisResponse
from app.services.ai_service import ai_service


router = APIRouter(prefix="/ai", tags=["ai"])


@router.post("/game-analysis", response_model=GameAnalysisResponse)
async def analyze_game(request: GameAnalysisRequest) -> GameAnalysisResponse:
    return await ai_service.analyze_game(request)
