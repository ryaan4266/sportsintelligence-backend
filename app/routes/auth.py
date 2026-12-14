from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import authentication_service_unavailable, get_current_user
from app.database import get_db
from app.models import User
from app.queries import authenticate_user, create_user, get_user_by_email
from app.schemas import TokenResponse, UserLogin, UserRead, UserRegister
from app.security import create_access_token


router = APIRouter(prefix="/auth", tags=["auth"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def register(payload: UserRegister, db: DbSession) -> User:
    email = str(payload.email)
    try:
        if get_user_by_email(db, email) is not None:
            raise HTTPException(
                status_code=409,
                detail="An account with this email already exists",
            )
        return create_user(db, email, payload.password)
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists",
        ) from error
    except SQLAlchemyError as error:
        db.rollback()
        raise authentication_service_unavailable() from error


@router.post("/login", response_model=TokenResponse)
def login(payload: UserLogin, db: DbSession) -> TokenResponse:
    try:
        user = authenticate_user(db, str(payload.email), payload.password)
    except SQLAlchemyError as error:
        db.rollback()
        raise authentication_service_unavailable() from error
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(access_token=create_access_token(user.id))


@router.get("/me", response_model=UserRead)
def get_me(current_user: CurrentUser) -> User:
    return current_user
