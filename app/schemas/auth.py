from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def normalize_email(value: str) -> str:
    return value.strip().casefold()


class EmailPasswordBase(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: str = Field(max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_submitted_email(cls, value: object) -> object:
        return normalize_email(value) if isinstance(value, str) else value


class UserRegister(EmailPasswordBase):
    password: str = Field(min_length=8, max_length=128)


class UserLogin(EmailPasswordBase):
    password: str = Field(min_length=1, max_length=128)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
