"""Authentication endpoints: register, login, and profile."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from scholium_api.adapters.rate_limit import RateLimiter
from scholium_api.auth.deps import CurrentUser, DbSession
from scholium_api.auth.security import create_access_token, hash_password, verify_password
from scholium_api.db.models import User

router = APIRouter(prefix="/v1/auth", tags=["auth"])
_register_limit = RateLimiter(max_requests=10, window_seconds=60, scope="auth_register")
_login_limit = RateLimiter(max_requests=20, window_seconds=60, scope="auth_login")


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=150)
    password: str = Field(min_length=8, max_length=128)
    default_role: Literal["instructor", "student"] = "instructor"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserProfile(BaseModel):
    id: str
    email: str
    full_name: str
    default_role: str


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserProfile


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_register_limit)],
)
async def register(payload: RegisterRequest, db: DbSession) -> AuthResponse:
    normalized_email = payload.email.strip().lower()
    existing = await db.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=normalized_email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        default_role=payload.default_role,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    token = create_access_token(user.id, user.email)
    return AuthResponse(
        access_token=token,
        user=UserProfile(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            default_role=user.default_role,
        ),
    )


@router.post("/login", response_model=AuthResponse, dependencies=[Depends(_login_limit)])
async def login(payload: LoginRequest, db: DbSession) -> AuthResponse:
    normalized_email = payload.email.strip().lower()
    user = await db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    token = create_access_token(user.id, user.email)
    return AuthResponse(
        access_token=token,
        user=UserProfile(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            default_role=user.default_role,
        ),
    )


@router.get("/me", response_model=UserProfile)
async def me(user: CurrentUser) -> UserProfile:
    return UserProfile(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        default_role=user.default_role,
    )
