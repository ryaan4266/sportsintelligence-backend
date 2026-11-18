from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.queries import SportsRecordNotFound
from app.services.live_game_service import SimulationUnavailableError, live_game_service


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
    except SimulationUnavailableError as error:
        await websocket.accept()
        await websocket.send_json(
            {
                "type": "simulation_unavailable",
                "detail": str(error),
                "data_kind": "simulation",
                "is_simulated": True,
            }
        )
        await websocket.close(code=1008)
        return
    finally:
        # The stream uses a detached immutable context. Release the database
        # connection before a potentially long-lived WebSocket subscription.
        db.close()

    await live_game_service.stream_game(websocket, context)
