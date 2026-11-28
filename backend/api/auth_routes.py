"""Authentication endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from backend.core.dependencies import DbDep, client_ip
from backend.models.user import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
    UserPublic,
    user_to_public,
)
from backend.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, request: Request, db: DbDep) -> UserPublic:
    """Self-register as a customer."""
    return user_to_public(auth_service.register_customer(db, body, client_ip(request)))


@router.post("/login", response_model=TokenPair)
def login(body: LoginRequest, request: Request, db: DbDep) -> TokenPair:
    return auth_service.login(db, body.email, body.password, client_ip(request))


@router.post("/refresh", response_model=TokenPair)
def refresh(body: RefreshRequest, request: Request, db: DbDep) -> TokenPair:
    """Exchange a refresh token for a new pair. The old refresh token is revoked."""
    return auth_service.refresh(db, body.refresh_token, client_ip(request))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(body: RefreshRequest, request: Request, db: DbDep) -> Response:
    auth_service.logout(db, body.refresh_token, client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
