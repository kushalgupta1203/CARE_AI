"""User profile and admin user-management endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status

from backend.core.dependencies import CurrentUser, DbDep, client_ip, require_role
from backend.models.user import (
    ActiveUpdate,
    CreateStaffRequest,
    PasswordChange,
    ProfileUpdate,
    Role,
    RoleUpdate,
    UserPublic,
    user_to_public,
)
from backend.services import auth_service

router = APIRouter(prefix="/users", tags=["users"])

AdminUser = Annotated[dict, Depends(require_role(Role.ADMIN))]


@router.get("/me", response_model=UserPublic)
def get_me(user: CurrentUser) -> UserPublic:
    return user_to_public(user)


@router.patch("/me", response_model=UserPublic)
def update_me(body: ProfileUpdate, user: CurrentUser, db: DbDep) -> UserPublic:
    return user_to_public(auth_service.update_profile(db, user, body))


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
def change_my_password(body: PasswordChange, user: CurrentUser, db: DbDep) -> Response:
    """Change password. All refresh tokens are revoked, so other sessions must log in again."""
    auth_service.change_password(db, user, body.current_password, body.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("", response_model=list[UserPublic])
def list_users(
    _admin: AdminUser,
    db: DbDep,
    role: Role | None = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[UserPublic]:
    return [user_to_public(u) for u in auth_service.list_users(db, role, skip, limit)]


@router.post("", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
def create_user(
    body: CreateStaffRequest, request: Request, admin: AdminUser, db: DbDep
) -> UserPublic:
    return user_to_public(auth_service.create_user_as_admin(db, admin, body, client_ip(request)))


@router.get("/{user_id}", response_model=UserPublic)
def get_user(user_id: str, _admin: AdminUser, db: DbDep) -> UserPublic:
    return user_to_public(auth_service.get_user(db, user_id))


@router.patch("/{user_id}/role", response_model=UserPublic)
def change_role(
    user_id: str, body: RoleUpdate, request: Request, admin: AdminUser, db: DbDep
) -> UserPublic:
    return user_to_public(auth_service.set_role(db, admin, user_id, body.role, client_ip(request)))


@router.patch("/{user_id}/active", response_model=UserPublic)
def change_active(
    user_id: str, body: ActiveUpdate, request: Request, admin: AdminUser, db: DbDep
) -> UserPublic:
    return user_to_public(
        auth_service.set_active(db, admin, user_id, body.is_active, client_ip(request))
    )
