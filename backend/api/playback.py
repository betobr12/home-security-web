"""Recorded playback search, timeline WebSocket streaming, controls, and MP4 clip download."""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from backend.media.recorder import remux_h264_to_mp4
from backend.media.streamer import MediaStreamer
from backend.state import AppState


def create_playback_router(state: AppState) -> APIRouter:
    router = APIRouter(tags=["Playback"])

    @router.get("/api/playback/{device_id}/files")
    async def search_recording_files(
        device_id: str,
        channel: int = Query(default=0),
        start_time: str = Query(..., description="YYYY-MM-DD HH:MM:SS"),
        end_time: str = Query(..., description="YYYY-MM-DD HH:MM:SS"),
        event: str = Query(default="*"),
    ) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            files = await client.search_files(
                channel=channel,
                start_time=start_time,
                end_time=end_time,
                event=event,
            )
            return {"device_id": device_id, "channel": channel, "files": files, "count": len(files)}
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @router.get("/api/playback/{device_id}/calendar")
    async def search_calendar(
        device_id: str,
        year: int = Query(...),
        month: int = Query(...),
        channel: int = Query(default=0),
    ) -> dict[str, Any]:
        try:
            client = await state.get_client(device_id, auto_connect=True)
            rsp = await client.search_calendar(year=year, month=month, channel=channel)
            return rsp
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @router.websocket("/ws/playback/{device_id}")
    async def ws_playback(
        ws: WebSocket,
        device_id: str,
        channel: int = Query(default=0),
        start_time: str = Query(...),
        end_time: str = Query(...),
        filename: str = Query(default=""),
        mode: str = Query(default=""),
    ) -> None:
        await ws.accept()
        stream_mode = (mode or state.settings.default_stream_mode).lower()
        try:
            client = await state.get_client(device_id, auto_connect=True)
        except Exception as exc:
            await ws.send_json({"error": str(exc)})
            await ws.close(code=1011)
            return

        ctrl_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def _recv_controls() -> None:
            try:
                while True:
                    text = await ws.receive_text()
                    with suppress(Exception):
                        cmd = json.loads(text)
                        await ctrl_queue.put(cmd)
            except (WebSocketDisconnect, asyncio.CancelledError):
                pass

        recv_task = asyncio.create_task(_recv_controls())
        streamer = MediaStreamer(
            ffmpeg_path=state.settings.ffmpeg_path,
            mode=stream_mode,
            transcode_hevc=state.settings.transcode_hevc_to_h264,
        )

        try:
            await ws.send_json(
                {
                    "type": "meta",
                    "mode": streamer.mode,
                    "device_id": device_id,
                    "channel": channel,
                    "start_time": start_time,
                    "end_time": end_time,
                    "filename": filename,
                }
            )
            async for chunk in streamer.stream_frames(
                client.stream_playback(
                    channel=channel,
                    start_time=start_time,
                    end_time=end_time,
                    filename=filename,
                    download=False,
                    control_queue=ctrl_queue,
                )
            ):
                await ws.send_bytes(chunk)
            await ws.send_json({"type": "eof"})
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            with suppress(Exception):
                await ws.send_json({"error": str(exc)})
        finally:
            recv_task.cancel()
            with suppress(asyncio.CancelledError):
                await recv_task
            with suppress(Exception):
                await ws.close()

    @router.post("/api/playback/{device_id}/download")
    async def download_clip(
        device_id: str,
        channel: int = Query(default=0),
        start_time: str = Query(...),
        end_time: str = Query(...),
        filename: str = Query(default=""),
    ) -> FileResponse:
        try:
            client = await state.get_client(device_id, auto_connect=True)
        except KeyError:
            raise HTTPException(status_code=404, detail="Device not found")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

        raw_chunks: list[bytes] = []
        codec = "h264"
        try:
            async for frame in client.stream_playback(
                channel=channel,
                start_time=start_time,
                end_time=end_time,
                filename=filename,
                download=True,
            ):
                if frame.kind in ("video_i", "video_p"):
                    codec = frame.codec
                    raw_chunks.append(frame.data)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Clip download failed: {exc}")

        if not raw_chunks:
            raise HTTPException(status_code=404, detail="No video frames returned for requested clip")

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = state.settings.recordings_dir / f"clip_{device_id}_ch{channel + 1}_{stamp}.mp4"
        try:
            await remux_h264_to_mp4(
                raw_annexb=b"".join(raw_chunks),
                output_path=out_path,
                codec=codec,
                ffmpeg_path=state.settings.ffmpeg_path,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

        return FileResponse(path=out_path, media_type="video/mp4", filename=out_path.name)

    return router
