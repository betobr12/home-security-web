"""Device management CRUD, LAN UDP discovery (port 34569), and login/logout endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.dvrip.client import DVRIPError
from backend.dvrip.discovery import discover_devices
from backend.state import AppState


class DeviceCreate(BaseModel):
    name: str = Field(default="Camera")
    host: str
    port: int = 34567
    http_port: int = 80
    username: str = "admin"
    password: str = ""
    channels: int = 1
    mac: str = ""
    serial: str = ""


class DeviceUpdate(BaseModel):
    name: str | None = None
    host: str | None = None
    port: int | None = None
    http_port: int | None = None
    username: str | None = None
    password: str | None = None
    channels: int | None = None


def create_devices_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/devices", tags=["Devices"])

    @router.get("")
    async def list_devices() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for dev in state.device_store.list_devices():
            item = dev.to_public_dict()
            client = state.clients.get(dev.id)
            item["connected"] = bool(client and client.connected)
            item["device_type"] = client.device_type if client else ""
            out.append(item)
        return out

    @router.post("")
    async def add_device(req: DeviceCreate) -> dict[str, Any]:
        dev = state.device_store.add(
            name=req.name,
            host=req.host,
            port=req.port,
            http_port=req.http_port,
            username=req.username,
            password=req.password,
            channels=req.channels,
            mac=req.mac,
            serial=req.serial,
        )
        return dev.to_public_dict()

    @router.put("/{device_id}")
    async def update_device(device_id: str, req: DeviceUpdate) -> dict[str, Any]:
        dev = state.device_store.update(
            device_id,
            name=req.name,
            host=req.host,
            port=req.port,
            http_port=req.http_port,
            username=req.username,
            password=req.password if req.password is not None else None,
            channels=req.channels,
        )
        if not dev:
            raise HTTPException(status_code=404, detail="Device not found")
        return dev.to_public_dict()

    @router.delete("/{device_id}")
    async def delete_device(device_id: str) -> dict[str, Any]:
        await state.disconnect_device(device_id)
        if not state.device_store.delete(device_id):
            raise HTTPException(status_code=404, detail="Device not found")
        return {"deleted": True, "device_id": device_id}

    @router.post("/{device_id}/connect")
    async def connect_device(device_id: str) -> dict[str, Any]:
        try:
            return await state.connect_device(device_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except DVRIPError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Connection failed: {exc}")

    @router.post("/{device_id}/disconnect")
    async def disconnect_device(device_id: str) -> dict[str, Any]:
        await state.disconnect_device(device_id)
        return {"connected": False, "device_id": device_id}

    @router.post("/discover")
    async def discover_lan_devices(timeout: float = 2.5) -> dict[str, Any]:
        timeout = max(0.5, min(timeout, 8.0))
        try:
            found = await discover_devices(
                timeout=timeout,
                discovery_port=state.settings.dvrip_discovery_port,
            )
            return {"devices": [d.to_dict() for d in found], "count": len(found)}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Discovery error: {exc}")

    return router
