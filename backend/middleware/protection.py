"""ASGI Protection Middleware: IP allowlist, sliding-window rate limiting, token auth, RBAC, security headers, and audit logging."""

from __future__ import annotations

import ipaddress
import json
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qs

from backend.crypto import verify_access_token
from backend.state import AppState

# Routes accessible without authentication even when auth_enabled=True
_PUBLIC_EXACT = {
    "/",
    "/api/health",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/status",
    "/Cmd-WebLocalCtrl",
    "/VideoPlay",
}
_PUBLIC_PREFIXES = ("/static/",)

# Endpoints allowed for 'viewer' role (all other protected endpoints require 'admin')
_VIEWER_ALLOWED_EXACT = {
    "/api/devices",
    "/api/recordings",
    "/api/auth/me",
    "/api/config/sections",
    "/ws/alarms",
}
_VIEWER_ALLOWED_PREFIXES = (
    "/api/playback/",
    "/ws/live/",
    "/ws/audio/",
    "/ws/playback/",
    "/ws/alarms/",
)


class SlidingWindowRateLimiter:
    """In-memory per-IP sliding-window rate limiter."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit_per_min: int) -> tuple[bool, int]:
        if limit_per_min <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - 60.0
        q = self._hits[key]
        while q and q[0] < cutoff:
            q.popleft()
        if len(q) >= limit_per_min:
            retry_after = max(1, int(60.0 - (now - q[0])))
            return False, retry_after
        q.append(now)
        return True, 0


def _parse_allowed_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return nets


def _is_ip_allowed(client_ip: str, networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network]) -> bool:
    if not networks:
        return True
    try:
        addr = ipaddress.ip_address(client_ip)
        return any(addr in net for net in networks)
    except ValueError:
        return False


def _extract_token(scope: dict[str, Any]) -> str:
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()

    raw_cookie = headers.get("cookie", "")
    if raw_cookie:
        cookie = SimpleCookie()
        cookie.load(raw_cookie)
        if "vpt_token" in cookie:
            return cookie["vpt_token"].value.strip()

    query = parse_qs(scope.get("query_string", b"").decode("utf-8", errors="ignore"))
    if "token" in query and query["token"]:
        return query["token"][0].strip()

    return ""


def _is_public_route(path: str) -> bool:
    if path in _PUBLIC_EXACT:
        return True
    return any(path.startswith(p) for p in _PUBLIC_PREFIXES)


def _is_viewer_allowed(method: str, path: str) -> bool:
    if path == "/api/auth/me" and method in ("GET", "PUT"):
        return True
    if path in _VIEWER_ALLOWED_EXACT and method in ("GET", "WS"):
        return True
    if any(path.startswith(p) for p in _VIEWER_ALLOWED_PREFIXES):
        return method in ("GET", "WS")
    return False


class ProtectionMiddleware:
    """Pure ASGI middleware enforcing IP allowlist, rate limiting, auth, RBAC, security headers, and audit logs."""

    def __init__(self, app: Any, state: AppState) -> None:
        self.app = app
        self.state = state
        self.limiter = SlidingWindowRateLimiter()
        self.allowed_nets = _parse_allowed_networks(state.settings.allowed_ips)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "/")
        method: str = "WS" if scope_type == "websocket" else scope.get("method", "GET").upper()
        client = scope.get("client")
        client_ip = client[0] if client else "127.0.0.1"
        settings = self.state.settings

        # 1. IP Allowlist check
        if not _is_ip_allowed(client_ip, self.allowed_nets):
            self.state.auth_store.log_audit("anonymous", client_ip, method, path, 403, "IP blocked by allowlist")
            await self._reject(scope_type, send, 403, "Forbidden: IP not allowed")
            return

        # 2. Sliding-window rate limit (skip static assets)
        if not path.startswith("/static/"):
            if path == "/api/auth/login":
                ok, retry = self.limiter.allow(f"login:{client_ip}", settings.login_rate_limit_per_min)
            else:
                ok, retry = self.limiter.allow(f"api:{client_ip}", settings.rate_limit_per_min)
            if not ok:
                self.state.auth_store.log_audit("anonymous", client_ip, method, path, 429, "Rate limit exceeded")
                await self._reject(
                    scope_type,
                    send,
                    429,
                    "Too many requests. Please slow down.",
                    extra_headers=[(b"retry-after", str(retry).encode("ascii"))],
                )
                return

        # 3. Authentication & RBAC (when auth_enabled=True)
        username = "anonymous"
        role = "admin"
        if settings.auth_enabled and not _is_public_route(path) and method != "OPTIONS":
            token = _extract_token(scope)
            claims = verify_access_token(token, settings.auth_secret) if token else None
            if not claims:
                self.state.auth_store.log_audit("anonymous", client_ip, method, path, 401, "Missing or invalid token")
                await self._reject(scope_type, send, 401, "Authentication required")
                return

            username = str(claims.get("sub", ""))
            role = str(claims.get("role", "viewer"))
            scope["vpt_user"] = {"username": username, "role": role}

            if role != "admin" and not _is_viewer_allowed(method, path):
                self.state.auth_store.log_audit(username, client_ip, method, path, 403, "Admin role required")
                await self._reject(scope_type, send, 403, "Forbidden: admin role required")
                return

        if scope_type == "websocket":
            await self.app(scope, receive, send)
            return

        # 4. Inject security headers & capture status code for audit log
        status_holder = {"code": 200}

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status_holder["code"] = int(message.get("status", 200))
                headers = list(message.get("headers", []))
                headers.extend(
                    [
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"SAMEORIGIN"),
                        (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    ]
                )
                if path.startswith("/api/"):
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)

        # Audit mutating or protected API calls
        if path.startswith("/api/") and method in ("POST", "PUT", "DELETE"):
            self.state.auth_store.log_audit(username, client_ip, method, path, status_holder["code"])

    @staticmethod
    async def _reject(
        scope_type: str,
        send: Any,
        status: int,
        detail: str,
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        if scope_type == "websocket":
            await send({"type": "websocket.close", "code": 4401 if status == 401 else 4403})
            return
        body = json.dumps({"detail": detail}).encode("utf-8")
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"x-content-type-options", b"nosniff"),
            *(extra_headers or []),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
