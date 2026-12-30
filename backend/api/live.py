"""Live view WebSocket streaming (fMP4 MSE / MJPEG), snapshots, and local MP4 recording."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

from backend.dvrip.protocol import MediaFrame
from backend.media.audio import alaw_to_pcm16
from backend.media.recorder import capture_jpeg_snapshot
from backend.state import AppState


def create_live_router(state: AppState) -> APIRouter:
    router = APIRouter(tags=["Live"])

    @router.websocket("/ws/live/{device_id}/{channel}")
    async def ws_live_stream(
        ws: WebSocket,
        device_id: str,
        channel: int,
        stream: str = Query(default="Main"),
        mode: str = Query(default=""),
    ) -> None:
        await ws.accept()
        stream_mode = (mode or state.settings.default_stream_mode).lower()
        if stream_mode not in ("fmp4", "mjpeg"):
            stream_mode = "fmp4"

        try:
            # Verify device exists & connect before subscribing
            await state.get_client(device_id, auto_connect=True)
        except Exception as exc:
            await ws.send_json({"error": str(exc)})
            await ws.close(code=1011)
            return

        def _on_frame(frame: MediaFrame) -> None:
            if frame.kind == "audio":
                state.publish_audio(device_id, channel, frame.data)
                return
            if frame.kind == "video_i":
                state.keyframe_cache[(device_id, channel)] = (frame.codec, frame.data)
            state.recordings.write_frame(device_id, channel, frame.data)

        session, bootstrap, q = await state.stream_hub.subscribe(
            device_id=device_id,
            channel=channel,
            stream_type=stream,
            mode=stream_mode,
            client_factory=lambda: state.get_client(device_id, auto_connect=True),
            on_frame=_on_frame,
        )

        try:
            await ws.send_json(
                {
                    "type": "meta",
                    "mode": session.mode,
                    "device_id": device_id,
                    "channel": channel,
                    "stream": stream,
                }
            )
            for init_chunk in bootstrap:
                await ws.send_bytes(init_chunk)

            while True:
                item = await q.get()
                if item is None:
                    break
                if isinstance(item, dict):
                    await ws.send_json(item)
                    break
                await ws.send_bytes(item)
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try:
                await ws.send_json({"error": str(exc)})
            except Exception:
                pass
        finally:
            session.unsubscribe(q)
            try:
                await ws.close()
            except Exception:
                pass

    @router.websocket("/ws/audio/{device_id}/{channel}")
    async def ws_live_audio(ws: WebSocket, device_id: str, channel: int) -> None:
        """Stream decoded 8kHz 16-bit LE PCM from the active channel's G.711A audio frames."""
        await ws.accept()
        q = state.subscribe_audio(device_id, channel)
        try:
            await ws.send_json({"type": "meta", "sample_rate": 8000, "format": "pcm16le_mono"})
            while True:
                g711a = await q.get()
                pcm = alaw_to_pcm16(g711a)
                if pcm:
                    await ws.send_bytes(pcm)
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            raise
        finally:
            state.unsubscribe_audio(device_id, channel, q)
            try:
                await ws.close()
            except Exception:
                pass

    @router.post("/api/live/{device_id}/{channel}/snapshot")
    async def take_snapshot(
        device_id: str,
        channel: int,
        stream: str = Query(default="Main"),
        save: bool = Query(default=True),
    ) -> Response:
        cached = state.keyframe_cache.get((device_id, channel))
        codec = "h264"
        raw_frame: bytes | None = None

        if cached:
            codec, raw_frame = cached
        else:
            # Grab a single I-frame directly from the camera if not currently streaming
            try:
                client = await state.get_client(device_id, auto_connect=True)
                async for frame in client.stream_live(channel=channel, stream_type=stream):
                    if frame.kind == "video_i":
                        codec = frame.codec
                        raw_frame = frame.data
                        state.keyframe_cache[(device_id, channel)] = (codec, raw_frame)
                        break
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Snapshot stream failed: {exc}")

        if not raw_frame:
            raise HTTPException(status_code=504, detail="No video keyframe received for snapshot")

        out_path = None
        if save:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = state.settings.snapshots_dir / f"{device_id}_ch{channel + 1}_{stamp}.jpg"

        try:
            jpeg_bytes = await capture_jpeg_snapshot(
                raw_annexb=raw_frame,
                output_path=out_path,
                codec=codec,
                ffmpeg_path=state.settings.ffmpeg_path,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

        headers = {}
        if out_path:
            headers["X-Saved-Path"] = str(out_path)
            headers["Content-Disposition"] = f'inline; filename="{out_path.name}"'
        return Response(content=jpeg_bytes, media_type="image/jpeg", headers=headers)

    @router.post("/api/live/{device_id}/{channel}/record/start")
    async def start_recording(device_id: str, channel: int) -> dict[str, Any]:
        cached = state.keyframe_cache.get((device_id, channel))
        codec = cached[0] if cached else "h264"
        try:
            rec = await state.recordings.start(device_id=device_id, channel=channel, codec=codec)
            if cached:
                state.recordings.write_frame(device_id, channel, cached[1])
            return {
                "recording": True,
                "device_id": device_id,
                "channel": channel,
                "file_path": str(rec.file_path),
                "filename": rec.file_path.name,
            }
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    @router.post("/api/live/{device_id}/{channel}/record/stop")
    async def stop_recording(device_id: str, channel: int) -> dict[str, Any]:
        info = await state.recordings.stop(device_id=device_id, channel=channel)
        if not info:
            return {"recording": False, "device_id": device_id, "channel": channel}
        return {"recording": False, **info}

    @router.get("/api/recordings")
    async def list_recordings() -> dict[str, Any]:
        files: list[dict[str, Any]] = []
        if state.settings.recordings_dir.exists():
            for p in sorted(state.settings.recordings_dir.glob("*.mp4"), reverse=True)[:100]:
                st = p.stat()
                files.append(
                    {
                        "filename": p.name,
                        "path": str(p),
                        "size_bytes": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    }
                )
        return {
            "active": state.recordings.list_active(),
            "files": files,
            "recordings_dir": str(state.settings.recordings_dir),
            "snapshots_dir": str(state.settings.snapshots_dir),
        }

    return router
