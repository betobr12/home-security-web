"""Shared live stream broadcaster (fan-out hub) so multiple devices share ONE upstream camera socket.

Even if one device watches in fMP4 (MSE) and another watches in MJPEG, only a single
DVRIP OPMonitor TCP connection is opened per (device_id, channel, stream_type).
"""

from __future__ import annotations

import asyncio
import logging
import struct
from contextlib import suppress
from typing import Any, AsyncIterator, Callable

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
    while pos + 5 <= end:
        nal_len = struct.unpack_from(">I", moof_mdat, pos)[0]
        if nal_len == 0 or pos + 4 + nal_len > end:
            break
        nal_type = moof_mdat[pos + 4] & 0x1F
        if nal_type == 5:
            return True
        pos += 4 + nal_len
    return False


class _ModePipeline:
    """Runs one MediaStreamer (fmp4 or mjpeg) fed by raw MediaFrames and fans out to WebSockets."""

    def __init__(
        self,
        mode: str,
        ffmpeg_path: str,
        transcode_hevc: bool,
        on_empty: Callable[[str], None],
    ) -> None:
        self.mode = mode
        self._ffmpeg_path = ffmpeg_path
        self._transcode_hevc = transcode_hevc
        self._on_empty = on_empty

        self.subscribers: set[asyncio.Queue[bytes | dict[str, Any] | None]] = set()
        self._frame_in: asyncio.Queue[MediaFrame | None] = asyncio.Queue(maxsize=128)
        self._task: asyncio.Task[None] | None = None
        self._stop_timer: asyncio.Task[None] | None = None

        # fMP4 late-joiner state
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

    def push_frame(self, frame: MediaFrame) -> None:
        if not self.subscribers:
            return
        if self._frame_in.full():
            with suppress(asyncio.QueueEmpty):
                self._frame_in.get_nowait()
        with suppress(asyncio.QueueFull):
            self._frame_in.put_nowait(frame)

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
            await asyncio.sleep(1.5)
            if not self.subscribers:
                await self.stop()
                self._on_empty(self.mode)
        except asyncio.CancelledError:
            pass

    async def stop(self) -> None:
        if self._stop_timer:
            self._stop_timer.cancel()
            self._stop_timer = None
        with suppress(asyncio.QueueFull):
            self._frame_in.put_nowait(None)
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

    async def _iter_frames(self) -> AsyncIterator[MediaFrame]:
        while True:
            frame = await self._frame_in.get()
            if frame is None:
                break
            yield frame

    async def _run(self) -> None:
        try:
            streamer = MediaStreamer(
                ffmpeg_path=self._ffmpeg_path,
                mode=self.mode,
                transcode_hevc=self._transcode_hevc,
            )
            async for chunk in streamer.stream_frames(self._iter_frames()):
                if self.mode == "fmp4":
                    self._ingest_fmp4_bytes(chunk)
                elif self.mode == "mjpeg":
                    self.last_jpeg = chunk
                self._broadcast(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Mode pipeline %s ended: %s", self.mode, exc)
            self._broadcast({"error": str(exc)})
        finally:
            self._broadcast(None)


class _CameraFeed:
    """Single upstream DVRIP OPMonitor TCP socket feeding one or more ModePipelines (fmp4/mjpeg)."""

    def __init__(
        self,
        key: tuple[str, int, str],
        client_factory: Callable[[], Any],
        ffmpeg_path: str,
        transcode_hevc: bool,
        on_frame: Callable[[MediaFrame], None],
        on_finished: Callable[[tuple[str, int, str]], None],
    ) -> None:
        self.key = key
        self.device_id, self.channel, self.stream_type = key
        self._client_factory = client_factory
        self._ffmpeg_path = ffmpeg_path
        self._transcode_hevc = transcode_hevc
        self._on_frame = on_frame
        self._on_finished = on_finished

        self.pipelines: dict[str, _ModePipeline] = {}
        self._latest_iframe: MediaFrame | None = None
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    def subscribe(
        self,
        mode: str,
    ) -> tuple[_ModePipeline, list[bytes], asyncio.Queue[bytes | dict[str, Any] | None]]:
        pipe = self.pipelines.get(mode)
        if pipe is None:
            pipe = _ModePipeline(
                mode=mode,
                ffmpeg_path=self._ffmpeg_path,
                transcode_hevc=self._transcode_hevc,
                on_empty=self._handle_pipe_empty,
            )
            self.pipelines[mode] = pipe
            pipe.start()
            # Seed newly started pipeline (e.g. MJPEG fallback) with latest I-frame immediately
            if self._latest_iframe is not None:
                pipe.push_frame(self._latest_iframe)
        bootstrap, q = pipe.subscribe()
        return pipe, bootstrap, q

    def _handle_pipe_empty(self, mode: str) -> None:
        self.pipelines.pop(mode, None)
        if not self.pipelines:
            asyncio.create_task(self.stop())

    async def stop(self) -> None:
        for pipe in list(self.pipelines.values()):
            await pipe.stop()
        self.pipelines.clear()
        if self._task and not self._task.done():
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._on_finished(self.key)

    async def _run(self) -> None:
        try:
            client = await self._client_factory()
            async for frame in client.stream_live(channel=self.channel, stream_type=self.stream_type):
                self._on_frame(frame)
                if frame.kind == "video_i":
                    self._latest_iframe = frame
                if frame.kind in ("video_i", "video_p"):
                    for pipe in list(self.pipelines.values()):
                        pipe.push_frame(frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Camera feed %s ended: %s", self.key, exc)
            for pipe in list(self.pipelines.values()):
                pipe._broadcast({"error": str(exc)})
        finally:
            for pipe in list(self.pipelines.values()):
                await pipe.stop()
            self.pipelines.clear()
            self._on_finished(self.key)


class LiveStreamHub:
    """Manages active camera feeds so all devices/modes share ONE upstream camera TCP stream."""

    def __init__(self, ffmpeg_path: str = "", transcode_hevc: bool = True) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.transcode_hevc = transcode_hevc
        self._feeds: dict[tuple[str, int, str], _CameraFeed] = {}
        self._lock = asyncio.Lock()

    async def subscribe(
        self,
        device_id: str,
        channel: int,
        stream_type: str,
        mode: str,
        client_factory: Callable[[], Any],
        on_frame: Callable[[MediaFrame], None],
    ) -> tuple[_ModePipeline, list[bytes], asyncio.Queue[bytes | dict[str, Any] | None]]:
        norm_stream = "Main" if str(stream_type).lower() in ("0", "main") else "Extra1"
        norm_mode = mode.lower() if mode.lower() in ("fmp4", "mjpeg") else "fmp4"
        key = (device_id, channel, norm_stream)

        async with self._lock:
            feed = self._feeds.get(key)
            if feed is None:
                feed = _CameraFeed(
                    key=key,
                    client_factory=client_factory,
                    ffmpeg_path=self.ffmpeg_path,
                    transcode_hevc=self.transcode_hevc,
                    on_frame=on_frame,
                    on_finished=lambda k: self._feeds.pop(k, None),
                )
                self._feeds[key] = feed
                feed.start()
            return feed.subscribe(norm_mode)

    async def stop_device(self, device_id: str) -> None:
        async with self._lock:
            targets = [f for k, f in self._feeds.items() if k[0] == device_id]
        for f in targets:
            await f.stop()

    async def stop_all(self) -> None:
        async with self._lock:
            targets = list(self._feeds.values())
        for f in targets:
            await f.stop()
