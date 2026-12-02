"""FastAPI entry point for VideoPlayTool Linux (Standalone Dashboard + /Cmd-WebLocalCtrl Bridge)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.alarms import create_alarms_router
from backend.api.auth import create_auth_router
from backend.api.config import create_config_router
from backend.api.devices import create_devices_router
from backend.api.live import create_live_router
from backend.api.playback import create_playback_router
from backend.api.ptz_audio import create_ptz_audio_router
from backend.bridge.local_ctrl import create_bridge_router
from backend.config_store import PROJECT_ROOT, AppSettings
from backend.media.ffmpeg_utils import resolve_ffmpeg_binary
from backend.middleware.protection import ProtectionMiddleware
from backend.state import AppState

logger = logging.getLogger("videoplaytool")


def create_app(settings: AppSettings | None = None, state: AppState | None = None) -> FastAPI:
    app_state = state or AppState(settings=settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await app_state.shutdown()

    app = FastAPI(
        title="VideoPlayTool Linux",
        description="Open-source reverse-engineered Linux replacement for Xiongmai/JFTech VideoPlayTool",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.app_state = app_state

    # Protection layer: IP allowlist, rate limit, HMAC token auth, RBAC, security headers & audit log
    app.add_middleware(ProtectionMiddleware, state=app_state)

    # Permissive CORS so LAN camera web UIs (http://192.168.x.x) can reach /Cmd-WebLocalCtrl
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Register REST, WebSocket, and /Cmd-WebLocalCtrl bridge routers
    app.include_router(create_auth_router(app_state))
    app.include_router(create_devices_router(app_state))
    app.include_router(create_live_router(app_state))
    app.include_router(create_playback_router(app_state))
    app.include_router(create_ptz_audio_router(app_state))
    app.include_router(create_config_router(app_state))
    app.include_router(create_alarms_router(app_state))
    app.include_router(create_bridge_router(app_state))

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        ffmpeg_bin = ""
        try:
            ffmpeg_bin = resolve_ffmpeg_binary(app_state.settings.ffmpeg_path)
        except FileNotFoundError:
            ffmpeg_bin = "missing"
        return {
            "status": "ok",
            "app": "VideoPlayTool Linux",
            "version": "1.0.0",
            "ffmpeg": ffmpeg_bin,
            "db_backend": app_state.settings.db_backend,
            "auth_enabled": app_state.settings.auth_enabled,
            "bridge_enabled": app_state.settings.bridge_enabled,
            "bridge_port": app_state.bridge_active_port,
            "recordings_dir": str(app_state.settings.recordings_dir),
            "snapshots_dir": str(app_state.settings.snapshots_dir),
        }

    frontend_dir = PROJECT_ROOT / "frontend"
    if frontend_dir.exists():
        app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

        @app.get("/")
        async def index() -> FileResponse:
            return FileResponse(frontend_dir / "index.html")

    return app


def _find_available_bridge_port(host: str, start_port: int, end_port: int = 54465) -> int:
    """Mirror VideoPlayTool.exe port scan (54455..54465) to find an available local TCP port."""
    for port in range(start_port, max(start_port, end_port) + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return start_port


async def _run_dual_servers(settings: AppSettings) -> None:
    """Run main standalone web dashboard AND optional drop-in 54455 bridge server concurrently."""
    state = AppState(settings=settings)
    app = create_app(settings=settings, state=state)

    servers: list[uvicorn.Server] = []
    main_cfg = uvicorn.Config(app, host=settings.host, port=settings.port, log_level="info")
    servers.append(uvicorn.Server(main_cfg))

    if settings.bridge_enabled and settings.bridge_port != settings.port:
        bridge_port = _find_available_bridge_port(settings.bridge_host, settings.bridge_port, 54465)
        state.bridge_active_port = bridge_port
        bridge_cfg = uvicorn.Config(
            app,
            host=settings.bridge_host,
            port=bridge_port,
            log_level="warning",
        )
        servers.append(uvicorn.Server(bridge_cfg))
        print(
            f"[VideoPlayTool Linux] Drop-in /Cmd-WebLocalCtrl bridge listening on "
            f"http://{settings.bridge_host}:{bridge_port}"
        )

    print(f"[VideoPlayTool Linux] Web Dashboard ready at http://{settings.host}:{settings.port}")
    await asyncio.gather(*(srv.serve() for srv in servers))


def main() -> None:
    parser = argparse.ArgumentParser(description="VideoPlayTool Linux Server")
    parser.add_argument("--config", type=Path, default=None, help="Path to settings.ini")
    parser.add_argument("--host", type=str, default=None, help="Override dashboard bind host")
    parser.add_argument("--port", type=int, default=None, help="Override dashboard bind port")
    parser.add_argument("--no-bridge", action="store_true", help="Disable secondary 54455 bridge listener")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    settings = AppSettings.load(args.config)
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    if args.no_bridge:
        settings.bridge_enabled = False

    asyncio.run(_run_dual_servers(settings))


if __name__ == "__main__":
    main()
