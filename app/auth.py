from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.queries import get_user_by_id
from app.security import InvalidTokenError, decode_access_token


bearer_scheme = HTTPBearer(auto_error=False)


def _authentication_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    if credentials is None or credentials.scheme.casefold() != "bearer":
        raise _authentication_error()

    try:
        user_id = decode_access_token(credentials.credentials)
    except InvalidTokenError as error:
        raise _authentication_error() from error

    user = get_user_by_id(db, user_id)
    if user is None or not user.is_active:
        raise _authentication_error()
    return user
