from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.queries import SportsRecordNotFound
from app.services.live_game_service import live_game_service


router = APIRouter(tags=["websockets"])

DbSession = Annotated[Session, Depends(get_db)]


@router.websocket("/ws/games/{game_id}")
async def stream_live_game(websocket: WebSocket, game_id: int, db: DbSession) -> None:
    if not live_game_service.is_allowed_origin(websocket.headers.get("origin")):
        await websocket.close(code=1008)
        return

    try:
        context = await run_in_threadpool(live_game_service.get_live_game_context, db, game_id)
    except SportsRecordNotFound:
        await websocket.close(code=1008)
        return
    except ValueError:
        await websocket.close(code=1011)
        return

    await live_game_service.stream_game(websocket, context)
