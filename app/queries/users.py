from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User
from app.schemas.auth import normalize_email
from app.security import hash_password, verify_password


_DUMMY_PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$nhLylsMZyR7G/z6DPNWB1g$"
    "XkxKP3Mbqc9fRiSO7407o1hsZjB8euYLAC6urMJF/ng"
)


def get_user_by_email(db: Session, email: str) -> User | None:
    statement = select(User).where(User.email == normalize_email(email))
    return db.scalars(statement).one_or_none()


def get_user_by_id(db: Session, user_id: int) -> User | None:
    return db.get(User, user_id)


def create_user(db: Session, email: str, password: str) -> User:
    user = User(email=normalize_email(email), password_hash=hash_password(password))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    user = get_user_by_email(db, email)
    password_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    password_is_valid = verify_password(password, password_hash)
    if user is None or not password_is_valid:
        return None
    if not user.is_active:
        return None
    return user
