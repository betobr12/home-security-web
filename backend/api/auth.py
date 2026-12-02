"""Authentication, RBAC user management, and security audit log API endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.crypto import create_access_token
from backend.state import AppState


class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=4, max_length=128)
    role: str = Field(default="viewer")


def create_auth_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["Security & Auth"])

    @router.get("/status")
    async def auth_status() -> dict[str, Any]:
        return {
            "auth_enabled": state.settings.auth_enabled,
            "db_backend": state.settings.db_backend,
        }

    @router.post("/login")
    async def login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        user = state.auth_store.authenticate_user(req.username, req.password)
        client_ip = request.client.host if request.client else "127.0.0.1"
        if not user:
            state.auth_store.log_audit(req.username, client_ip, "POST", "/api/auth/login", 401, "Invalid credentials")
            raise HTTPException(status_code=401, detail="Invalid username or password")

        token = create_access_token(
            username=user.username,
            role=user.role,
            secret=state.settings.auth_secret,
            ttl_minutes=state.settings.token_ttl_minutes,
        )
        response.set_cookie(
            key="vpt_token",
            value=token,
            httponly=False,
            samesite="lax",
            max_age=state.settings.token_ttl_minutes * 60,
        )
        state.auth_store.log_audit(user.username, client_ip, "POST", "/api/auth/login", 200, "Login success")
        return {
            "token": token,
            "user": user.to_dict(),
            "expires_in_minutes": state.settings.token_ttl_minutes,
        }

    @router.post("/logout")
    async def logout(response: Response) -> dict[str, Any]:
        response.delete_cookie("vpt_token")
        return {"ok": True}

    @router.get("/me")
    async def me(request: Request) -> dict[str, Any]:
        user = request.scope.get("vpt_user")
        if not user:
            return {
                "auth_enabled": state.settings.auth_enabled,
                "user": {"username": "local-admin", "role": "admin"},
            }
        return {"auth_enabled": True, "user": user}

    @router.get("/users")
    async def list_users() -> dict[str, Any]:
        return {"users": [u.to_dict() for u in state.auth_store.list_users()]}

    @router.post("/users")
    async def create_user(req: UserCreateRequest) -> dict[str, Any]:
        try:
            user = state.auth_store.create_user(req.username, req.password, role=req.role)
            return {"user": user.to_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=409, detail=f"Could not create user: {exc}")

    @router.delete("/users/{username}")
    async def delete_user(username: str, request: Request) -> dict[str, Any]:
        current = request.scope.get("vpt_user", {}).get("username")
        if current and current == username:
            raise HTTPException(status_code=400, detail="Cannot delete currently logged-in user")
        if not state.auth_store.delete_user(username):
            raise HTTPException(status_code=404, detail="User not found")
        return {"deleted": True, "username": username}

    @router.get("/audit")
    async def get_audit_logs(limit: int = 100) -> dict[str, Any]:
        limit = max(1, min(limit, 500))
        return {"logs": state.auth_store.list_audit_logs(limit=limit)}

    return router
