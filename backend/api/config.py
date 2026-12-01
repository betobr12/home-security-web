"""Device configuration API (structured endpoints + open raw JSON editor for any Xiongmai section)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.state import AppState


class ConfigWriteRequest(BaseModel):
    value: Any


# Commonly edited Xiongmai / JFTech JSON configuration sections
COMMON_CONFIG_SECTIONS = [
    "General.General",
    "General.Location",
    "NetWork.NetCommon",
    "NetWork.NetDHCP",
    "NetWork.NetNTP",
    "NetWork.NetRTSP",
    "Simplify.Encode",
    "Detect.MotionDetect",
    "Detect.BlindDetect",
    "Detect.LossDetect",
    "Detect.HumanDetection",
    "Camera.Param",
    "AVEnc.VideoColor",
    "AVEnc.VideoWidget",
    "Record",
    "Storage.StoragePosition",
    "Uart.PTZ",
]


def create_config_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/config", tags=["Device Configuration"])

    @router.get("/sections")
    async def list_common_sections() -> dict[str, Any]:
        return {"sections": COMMON_CONFIG_SECTIONS}

    @router.get("/{device_id}/system")
    async def get_system_overview(device_id: str) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            sys_info = await client.get_system_info("SystemInfo")
            storage_info = await client.get_system_info("StorageInfo")
            dev_time = await client.get_time()
            ability = await client.get_ability("SystemFunction")
            return {
                "system_info": sys_info.get("SystemInfo", sys_info),
                "storage_info": storage_info.get("StorageInfo", storage_info),
                "time": dev_time.get("OPTimeQuery", dev_time),
                "ability": ability.get("SystemFunction", ability),
            }
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @router.get("/{device_id}/users")
    async def get_users_and_groups(device_id: str) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            users = await client.get_users()
            groups = await client.get_groups()
            return {
                "users": users.get("Users", users),
                "groups": groups.get("Groups", groups),
            }
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @router.get("/{device_id}/section/{section_name:path}")
    async def get_config_section(device_id: str, section_name: str) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            rsp = await client.get_config(section_name)
            return {
                "section": section_name,
                "ret": rsp.get("Ret", 100),
                "value": rsp.get(section_name, rsp),
                "raw": rsp,
            }
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @router.put("/{device_id}/section/{section_name:path}")
    async def set_config_section(
        device_id: str,
        section_name: str,
        req: ConfigWriteRequest,
    ) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            rsp = await client.set_config(section_name, req.value)
            ret = rsp.get("Ret", 100)
            return {
                "ok": ret in (100, 150, 603),
                "reboot_required": ret == 150,
                "ret": ret,
                "response": rsp,
            }
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @router.post("/{device_id}/reboot")
    async def reboot_device(device_id: str) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            rsp = await client.reboot()
            return {"ok": rsp.get("Ret", 100) == 100, "response": rsp}
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    return router
