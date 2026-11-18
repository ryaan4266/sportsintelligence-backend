from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db


router = APIRouter()


@router.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "Athena Sports Intelligence API",
    }


@router.get("/ready")
def readiness_check(db: Annotated[Session, Depends(get_db)]):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not ready",
        ) from error
    return {
        "status": "ready",
        "service": "Athena Sports Intelligence API",
        "database": "available",
    }
