"""Real-time alarm push WebSocket and live protocol debug inspector stream."""

from __future__ import annotations

import asyncio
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

    @router.websocket("/ws/alarms")
    async def ws_all_alarms(ws: WebSocket) -> None:
        """Subscribe to real-time alarms across all currently connected cameras."""
        await ws.accept()
        connected_ids = [dev_id for dev_id, c in state.clients.items() if c.connected]
        if not connected_ids:
            await ws.send_json({"type": "info", "message": "No connected cameras. Connect a camera first."})
            await ws.close()
            return

        out_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)

        async def _pump_device(dev_id: str) -> None:
            dev = state.device_store.get(dev_id)
            dev_name = dev.name if dev else dev_id
            try:
                client = await state.get_client(dev_id, auto_connect=False)
                await out_q.put({"type": "subscribed", "device_id": dev_id, "device_name": dev_name})
                async for alarm in client.iter_alarms():
                    await out_q.put(
                        {"type": "alarm", "device_id": dev_id, "device_name": dev_name, "data": alarm}
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                with suppress(Exception):
                    await out_q.put({"type": "error", "device_id": dev_id, "error": str(exc)})

        tasks = [asyncio.create_task(_pump_device(did)) for did in connected_ids]
        try:
            while True:
                msg = await out_q.get()
                await ws.send_json(msg)
        except WebSocketDisconnect:
            pass
        finally:
            for t in tasks:
                t.cancel()
            with suppress(Exception):
                await ws.close()

    @router.websocket("/ws/alarms/{device_id}")
    async def ws_device_alarms(ws: WebSocket, device_id: str) -> None:
        await ws.accept()
        dev = state.device_store.get(device_id)
        dev_name = dev.name if dev else device_id
        try:
            client = await state.get_client(device_id, auto_connect=True)
            await ws.send_json({"type": "subscribed", "device_id": device_id, "device_name": dev_name})
            async for alarm in client.iter_alarms():
                await ws.send_json({"type": "alarm", "device_id": device_id, "device_name": dev_name, "data": alarm})
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            with suppress(Exception):
                await ws.send_json({"type": "error", "device_id": device_id, "error": str(exc)})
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
