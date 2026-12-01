"""Real-time alarm push WebSocket and live protocol debug inspector stream."""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.state import AppState


def create_alarms_router(state: AppState) -> APIRouter:
    router = APIRouter(tags=["Alarms & Debug"])

    @router.get("/api/debug/history")
    async def get_debug_history() -> dict[str, Any]:
        return {
            "events": list(state.debug_history),
            "bridge_port": state.bridge_active_port,
        }

    @router.websocket("/ws/alarms/{device_id}")
    async def ws_device_alarms(ws: WebSocket, device_id: str) -> None:
        await ws.accept()
        try:
            client = await state.get_client(device_id, auto_connect=True)
            await ws.send_json({"type": "subscribed", "device_id": device_id})
            async for alarm in client.iter_alarms():
                await ws.send_json({"type": "alarm", "device_id": device_id, "data": alarm})
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            with suppress(Exception):
                await ws.send_json({"type": "error", "error": str(exc)})
        finally:
            with suppress(Exception):
                await ws.close()

    @router.websocket("/ws/debug")
    async def ws_debug_stream(ws: WebSocket) -> None:
        await ws.accept()
        q = state.subscribe_debug()
        try:
            for item in list(state.debug_history)[-50:]:
                await ws.send_json(item)
            while True:
                item = await q.get()
                await ws.send_json(item)
        except WebSocketDisconnect:
            pass
        finally:
            state.unsubscribe_debug(q)
            with suppress(Exception):
                await ws.close()

    return router
