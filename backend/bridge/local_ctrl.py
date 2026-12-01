"""Drop-in Linux replacement for VideoPlayTool.exe local HTTP & WebSocket protocol.

Implements:
  - POST /Cmd-WebLocalCtrl (MainType 1, 33, 99)
  - WS   /VideoPlay        (MainType 2, 3, 4, 5, 8, 9, 11, 12, 16, 18, 20, 24, 37)

Port binding range reverse-engineered from VideoPlayTool.exe (0x140068c10): 54455..54465.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

from backend.dvrip.client import DVRIPClient, DVRIPError
from backend.state import AppState

EXE_VERSION = "4.0.9.1"
WEB_VERSION = "V5.1.3.8"


def create_bridge_router(state: AppState) -> APIRouter:
    router = APIRouter(tags=["VideoPlayTool Bridge"])

    @router.post("/Cmd-WebLocalCtrl")
    async def cmd_web_local_ctrl(request: Request) -> dict[str, Any]:
        raw_body = await request.body()
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            return {"MainRsp": 0, "SubRsp": 0, "Ret": -10008}

        main_type = int(body.get("MainType", 0))
        sub_type = int(body.get("SubType", 0))
        state.emit_debug(
            {
                "protocol": "bridge-http",
                "direction": "RX",
                "endpoint": "/Cmd-WebLocalCtrl",
                "detail": body,
            }
        )

        # MainType 1: Plugin version & capability check
        if main_type == 1:
            rsp = {
                "MainRsp": 1,
                "SubRsp": sub_type,
                "Version": WEB_VERSION,
                "WebStyle": body.get("WebStyle", "general"),
                "ExeVersion": EXE_VERSION,
                "AutoPreviewNum": state.settings.auto_preview_num,
                "Ret": 100,
            }
        # MainType 33: Initialize PrintLogEn & WebStyle check
        elif main_type == 33:
            rsp = {
                "MainRsp": 33,
                "SubRsp": sub_type,
                "PrintLogEn": 1 if state.settings.print_log else 0,
                "Ret": 100,
            }
        # MainType 99: Return local WebSocket port for ws://127.0.0.1:<port>/VideoPlay
        elif main_type == 99:
            port = request.url.port or state.bridge_active_port
            rsp = {
                "MainRsp": 99,
                "SubRsp": sub_type,
                "port": port,
                "Ret": 100,
            }
        else:
            rsp = {"MainRsp": main_type, "SubRsp": sub_type, "Ret": 100}

        state.emit_debug(
            {
                "protocol": "bridge-http",
                "direction": "TX",
                "endpoint": "/Cmd-WebLocalCtrl",
                "detail": rsp,
            }
        )
        return rsp

    @router.websocket("/VideoPlay")
    async def ws_video_play(ws: WebSocket) -> None:
        await ws.accept()
        session_client: DVRIPClient | None = None
        state.emit_debug({"protocol": "bridge-ws", "direction": "OPEN", "detail": "/VideoPlay"})

        try:
            while True:
                raw_text = await ws.receive_text()
                try:
                    msg = json.loads(raw_text)
                except Exception:
                    await ws.send_json({"MainRsp": 0, "SubRsp": 0, "Ret": -10008})
                    continue

                main_type = int(msg.get("MainType", 0))
                sub_type = int(msg.get("SubType", 0))
                state.emit_debug({"protocol": "bridge-ws", "direction": "RX", "detail": msg})

                rsp: dict[str, Any] = {"MainRsp": main_type, "SubRsp": sub_type, "Ret": 100}

                # MainType 8: Login to camera/DVR
                if main_type == 8:
                    ip = str(msg.get("IP") or msg.get("Host") or "127.0.0.1")
                    port = int(msg.get("Port") or msg.get("TCPPort") or state.settings.dvrip_default_port)
                    user = str(msg.get("UserName") or msg.get("User") or "admin")
                    pwd = str(msg.get("PassWord") or msg.get("Password") or "")
                    if session_client:
                        await session_client.close()
                    session_client = DVRIPClient(
                        host=ip,
                        port=port,
                        username=user,
                        password=pwd,
                        timeout=state.settings.dvrip_connect_timeout,
                        debug_callback=state.emit_debug,
                    )
                    try:
                        info = await session_client.connect()
                        rsp["ChannelNum"] = session_client.channel_num
                        rsp["DeviceType"] = session_client.device_type
                        rsp["LoginInfo"] = info
                    except DVRIPError as exc:
                        rsp["Ret"] = exc.ret_code or -10007
                        rsp["Error"] = str(exc)
                        session_client = None
                    except Exception as exc:
                        rsp["Ret"] = -10009
                        rsp["Error"] = str(exc)
                        session_client = None

                # MainType 9: Logout
                elif main_type == 9:
                    if session_client:
                        await session_client.close()
                        session_client = None

                # MainType 18: Client Config (RecPath, CapPath, DownPath)
                elif main_type == 18:
                    if sub_type in (51, 52):
                        rsp.update(
                            {
                                "RecPath": str(state.settings.recordings_dir),
                                "CapPath": str(state.settings.snapshots_dir),
                                "DownPath": str(state.settings.recordings_dir),
                                "RecordType": 0,
                            }
                        )
                    elif sub_type == 50:
                        rsp["Saved"] = True

                # MainType 24: PTZ Control
                elif main_type == 24:
                    if not session_client or not session_client.connected:
                        rsp["Ret"] = -10009
                    else:
                        ch = int(msg.get("Channel", 0))
                        step = int(msg.get("Step", 4))
                        preset = int(msg.get("Preset", -1))
                        cmd_map = {
                            0: "up",
                            1: "down",
                            2: "left",
                            3: "right",
                            4: "zoom_in",
                            5: "zoom_out",
                            6: "focus_near",
                            7: "focus_far",
                            8: "iris_large",
                            9: "iris_small",
                            10: "set_preset",
                            11: "goto_preset",
                            12: "clear_preset",
                        }
                        cmd_name = cmd_map.get(sub_type, str(msg.get("Command", "up")))
                        try:
                            ptz_rsp = await session_client.ptz_control(
                                channel=ch,
                                command=cmd_name,
                                step=step,
                                preset=preset,
                                stop=bool(msg.get("Stop", False)),
                            )
                            rsp["Ret"] = ptz_rsp.get("Ret", 100)
                        except Exception as exc:
                            rsp["Ret"] = -10007
                            rsp["Error"] = str(exc)

                # MainType 4 / 5: Live Preview & Playback status acknowledgement
                elif main_type == 4:
                    rsp["Channel"] = int(msg.get("Channel", 0))
                    rsp["Stream"] = int(msg.get("Stream", 0))
                    rsp["WebAppUrl"] = f"http://{state.settings.host}:{state.settings.port}/"

                elif main_type == 5:
                    if sub_type == 34 and session_client and session_client.connected:
                        ch = int(msg.get("Channel", 0))
                        begin = str(msg.get("BeginTime", ""))
                        end = str(msg.get("EndTime", ""))
                        try:
                            rsp["Files"] = await session_client.search_files(ch, begin, end)
                        except Exception as exc:
                            rsp["Ret"] = -10007
                            rsp["Error"] = str(exc)

                # MainType 37: Version check
                elif main_type == 37:
                    rsp["Version"] = WEB_VERSION
                    rsp["ExeVersion"] = EXE_VERSION

                # MainType 2, 3, 11, 12, 16, 20, etc.: clean ACK
                state.emit_debug({"protocol": "bridge-ws", "direction": "TX", "detail": rsp})
                await ws.send_json(rsp)

        except WebSocketDisconnect:
            pass
        finally:
            if session_client:
                await session_client.close()
            state.emit_debug({"protocol": "bridge-ws", "direction": "CLOSE", "detail": "/VideoPlay"})

    return router
