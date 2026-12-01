"""PTZ control endpoints and two-way audio / Push-to-Talk WebSocket (G.711A 8kHz)."""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from backend.dvrip.constants import PTZ_COMMANDS
from backend.media.audio import pcm16_to_alaw
from backend.state import AppState


class PTZRequest(BaseModel):
    command: str
    step: int = 4
    preset: int = -1
    stop: bool = False


def create_ptz_audio_router(state: AppState) -> APIRouter:
    router = APIRouter(tags=["PTZ & Audio"])

    @router.get("/api/ptz/commands")
    async def list_ptz_commands() -> dict[str, Any]:
        return {"commands": PTZ_COMMANDS}

    @router.post("/api/ptz/{device_id}/{channel}")
    async def send_ptz(device_id: str, channel: int, req: PTZRequest) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            rsp = await client.ptz_control(
                channel=channel,
                command=req.command,
                step=req.step,
                preset=req.preset,
                stop=req.stop,
            )
            return {"ok": rsp.get("Ret", 100) == 100, "response": rsp}
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @router.websocket("/ws/talk/{device_id}")
    async def ws_two_way_talk(ws: WebSocket, device_id: str) -> None:
        """Accepts 8kHz 16-bit LE PCM binary audio frames from browser mic and transmits G.711A to camera."""
        await ws.accept()
        talk = None
        try:
            client = await state.get_client(device_id, auto_connect=True)
            talk = await client.open_talk_session()
            await ws.send_json({"type": "ready", "format": "pcm16le_8000_mono"})

            while True:
                data = await ws.receive_bytes()
                if not data:
                    continue
                alaw = pcm16_to_alaw(data)
                # Send in 320-byte chunks (~40ms at 8kHz G.711A) for smooth playback on camera speaker
                for offset in range(0, len(alaw), 320):
                    await talk.send_g711a(alaw[offset : offset + 320])
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            with suppress(Exception):
                await ws.send_json({"error": str(exc)})
        finally:
            if talk:
                await talk.close()
            with suppress(Exception):
                await ws.close()

    return router
