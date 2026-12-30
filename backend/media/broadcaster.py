"""Shared live stream broadcaster (fan-out hub) so multiple devices can watch the same camera simultaneously."""

from __future__ import annotations

import asyncio
import logging
import struct
from contextlib import suppress
from typing import Any, Callable

from backend.dvrip.protocol import MediaFrame
from backend.media.streamer import MediaStreamer

logger = logging.getLogger(__name__)


def _mdat_has_h264_idr(moof_mdat: bytes) -> bool:
    """Check if a moof+mdat fragment contains an H.264 IDR keyframe NAL (type 5)."""
    idx = moof_mdat.find(b"mdat")
    if idx < 4:
        return False
    pos = idx + 4
    end = len(moof_mdat)
    # Scan AVCC length-prefixed NAL units inside mdat
    while pos + 5 <= end:
        nal_len = struct.unpack_from(">I", moof_mdat, pos)[0]
        if nal_len == 0 or pos + 4 + nal_len > end:
            break
        nal_type = moof_mdat[pos + 4] & 0x1F
        if nal_type == 5:
            return True
        pos += 4 + nal_len
    return False


class _StreamSession:
    """Single upstream DVRIP + FFmpeg stream fanned out to N WebSocket subscribers."""

    def __init__(
        self,
        key: tuple[str, int, str, str],
        client_factory: Callable[[], Any],
        ffmpeg_path: str,
        transcode_hevc: bool,
        on_frame: Callable[[MediaFrame], None],
        on_finished: Callable[[tuple[str, int, str, str]], None],
    ) -> None:
        self.key = key
        self.device_id, self.channel, self.stream_type, self.mode = key
        self._client_factory = client_factory
        self._ffmpeg_path = ffmpeg_path
        self._transcode_hevc = transcode_hevc
        self._on_frame = on_frame
        self._on_finished = on_finished

        self.subscribers: set[asyncio.Queue[bytes | dict[str, Any] | None]] = set()
        self._task: asyncio.Task[None] | None = None
        self._stop_timer: asyncio.Task[None] | None = None

        # fMP4 late-joiner state: ftyp+moov init segment + latest GOP (starting at IDR keyframe)
        self._box_buf = bytearray()
        self.init_segment = bytearray()
        self.has_init = False
        self._pending_moof: bytes | None = None
        self.gop_chunks: list[bytes] = []

        # MJPEG late-joiner state
        self.last_jpeg: bytes | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    def subscribe(self) -> tuple[list[bytes], asyncio.Queue[bytes | dict[str, Any] | None]]:
        if self._stop_timer:
            self._stop_timer.cancel()
            self._stop_timer = None

        q: asyncio.Queue[bytes | dict[str, Any] | None] = asyncio.Queue(maxsize=64)
        self.subscribers.add(q)

        bootstrap: list[bytes] = []
        if self.mode == "fmp4" and self.has_init:
            bootstrap.append(bytes(self.init_segment))
            bootstrap.extend(self.gop_chunks)
        elif self.mode == "mjpeg" and self.last_jpeg:
            bootstrap.append(self.last_jpeg)
        return bootstrap, q

    def unsubscribe(self, q: asyncio.Queue[bytes | dict[str, Any] | None]) -> None:
        self.subscribers.discard(q)
        if not self.subscribers and self._stop_timer is None:
            self._stop_timer = asyncio.create_task(self._delayed_stop())

    async def _delayed_stop(self) -> None:
        try:
            # Brief grace period so page refreshes / quick reconnects reuse the stream
            await asyncio.sleep(1.5)
            if not self.subscribers:
                await self.stop()
        except asyncio.CancelledError:
            pass

    async def stop(self) -> None:
        if self._stop_timer:
            self._stop_timer.cancel()
            self._stop_timer = None
        if self._task and not self._task.done():
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._broadcast(None)

    def _broadcast(self, item: bytes | dict[str, Any] | None) -> None:
        for q in list(self.subscribers):
            if q.full():
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with suppress(asyncio.QueueFull):
                q.put_nowait(item)

    def _ingest_fmp4_bytes(self, chunk: bytes) -> None:
        """Parse ISO BMFF boxes to cache init segment (ftyp+moov) & current GOP for late joiners."""
        self._box_buf.extend(chunk)
        while len(self._box_buf) >= 8:
            box_size = struct.unpack_from(">I", self._box_buf, 0)[0]
            box_type = bytes(self._box_buf[4:8])
            if box_size < 8 or box_size > 32 * 1024 * 1024:
                self._box_buf.clear()
                break
            if len(self._box_buf) < box_size:
                break

            box = bytes(self._box_buf[:box_size])
            del self._box_buf[:box_size]

            if box_type in (b"ftyp", b"moov"):
                self.init_segment.extend(box)
                if box_type == b"moov":
                    self.has_init = True
            elif box_type == b"moof":
                self._pending_moof = box
            elif box_type == b"mdat":
                frag = (self._pending_moof or b"") + box
                self._pending_moof = None
                if _mdat_has_h264_idr(frag):
                    self.gop_chunks = [frag]
                elif self.gop_chunks:
                    self.gop_chunks.append(frag)
                    if len(self.gop_chunks) > 90:
                        self.gop_chunks = self.gop_chunks[-90:]

    async def _run(self) -> None:
        try:
            client = await self._client_factory()
            streamer = MediaStreamer(
                ffmpeg_path=self._ffmpeg_path,
                mode=self.mode,
                transcode_hevc=self._transcode_hevc,
            )
            async for chunk in streamer.stream_frames(
                client.stream_live(channel=self.channel, stream_type=self.stream_type),
                on_video_frame=self._on_frame,
            ):
                if self.mode == "fmp4":
                    self._ingest_fmp4_bytes(chunk)
                elif self.mode == "mjpeg":
                    self.last_jpeg = chunk
                self._broadcast(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Stream session %s ended with error: %s", self.key, exc)
            self._broadcast({"error": str(exc)})
        finally:
            self._broadcast(None)
            self._on_finished(self.key)


class LiveStreamHub:
    """Manages active live stream sessions so multiple clients share one camera TCP stream."""

    def __init__(self, ffmpeg_path: str = "", transcode_hevc: bool = True) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.transcode_hevc = transcode_hevc
        self._sessions: dict[tuple[str, int, str, str], _StreamSession] = {}
        self._lock = asyncio.Lock()

    async def subscribe(
        self,
        device_id: str,
        channel: int,
        stream_type: str,
        mode: str,
        client_factory: Callable[[], Any],
        on_frame: Callable[[MediaFrame], None],
    ) -> tuple[_StreamSession, list[bytes], asyncio.Queue[bytes | dict[str, Any] | None]]:
        norm_stream = "Main" if str(stream_type).lower() in ("0", "main") else "Extra1"
        norm_mode = mode.lower() if mode.lower() in ("fmp4", "mjpeg") else "fmp4"
        key = (device_id, channel, norm_stream, norm_mode)

        async with self._lock:
            session = self._sessions.get(key)
            if session is None:
                session = _StreamSession(
                    key=key,
                    client_factory=client_factory,
                    ffmpeg_path=self.ffmpeg_path,
                    transcode_hevc=self.transcode_hevc,
                    on_frame=on_frame,
                    on_finished=lambda k: self._sessions.pop(k, None),
                )
                self._sessions[key] = session
                session.start()
            bootstrap, q = session.subscribe()
            return session, bootstrap, q

    async def stop_device(self, device_id: str) -> None:
        async with self._lock:
            targets = [s for k, s in self._sessions.items() if k[0] == device_id]
        for s in targets:
            await s.stop()

    async def stop_all(self) -> None:
        async with self._lock:
            targets = list(self._sessions.values())
        for s in targets:
            await s.stop()
