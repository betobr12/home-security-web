"""Async FFmpeg pipeline converting raw H.264/H.265 Annex-B frames to browser fMP4 (MSE) or MJPEG."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import AsyncIterator

from backend.dvrip.protocol import MediaFrame
from .ffmpeg_utils import resolve_ffmpeg_binary

logger = logging.getLogger(__name__)


class MediaStreamer:
    """Streams demuxed DVRIP video frames through FFmpeg into fragmented MP4 or MJPEG chunks."""

    def __init__(
        self,
        ffmpeg_path: str = "",
        mode: str = "fmp4",
        transcode_hevc: bool = True,
    ) -> None:
        self.ffmpeg_bin = resolve_ffmpeg_binary(ffmpeg_path)
        self.mode = mode.lower() if mode.lower() in ("fmp4", "mjpeg") else "fmp4"
        self.transcode_hevc = transcode_hevc

    def _build_ffmpeg_cmd(self, input_codec: str) -> list[str]:
        in_fmt = "hevc" if input_codec == "h265" else "h264"
        base = [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-probesize",
            "32768",
            "-analyzeduration",
            "100000",
            "-fflags",
            "nobuffer+discardcorrupt+genpts",
            "-flags",
            "low_delay",
            "-f",
            in_fmt,
            "-i",
            "pipe:0",
        ]

        if self.mode == "mjpeg":
            return base + [
                "-an",
                "-vf",
                "scale=min(1280\\,iw):-2",
                "-c:v",
                "mjpeg",
                "-q:v",
                "7",
                "-flush_packets",
                "1",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "pipe:1",
            ]

        # Fragmented MP4 for HTML5 MediaSource Extensions (MSE)
        if input_codec == "h265" and self.transcode_hevc:
            vcodec_args = [
                "-vf",
                "scale=min(1280\\,iw):-2",
                "-c:v",
                "libx264",
                "-profile:v",
                "baseline",
                "-level",
                "4.1",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-g",
                "15",
                "-keyint_min",
                "15",
                "-bf",
                "0",
            ]
        else:
            vcodec_args = ["-c:v", "copy"]

        return base + [
            "-an",
            *vcodec_args,
            "-flush_packets",
            "1",
            "-f",
            "mp4",
            "-movflags",
            "frag_keyframe+empty_moov+default_base_moof+frag_every_frame",
            "pipe:1",
        ]

    async def stream_frames(
        self,
        frame_iter: AsyncIterator[MediaFrame],
        on_video_frame=None,
    ) -> AsyncIterator[bytes]:
        """Consume MediaFrame objects and yield browser-ready fMP4 chunks or JPEG frames."""
        proc: asyncio.subprocess.Process | None = None
        codec: str | None = None
        queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=64)
        reader_task: asyncio.Task[None] | None = None
        writer_task: asyncio.Task[None] | None = None

        async def _pump_stdout(stdout: asyncio.StreamReader) -> None:
            try:
                if self.mode == "mjpeg":
                    buf = bytearray()
                    while True:
                        chunk = await stdout.read(32768)
                        if not chunk:
                            break
                        buf.extend(chunk)
                        # Extract complete JPEG images bounded by SOI (FFD8) .. EOI (FFD9)
                        while True:
                            soi = buf.find(b"\xff\xd8")
                            if soi < 0:
                                buf.clear()
                                break
                            if soi > 0:
                                del buf[:soi]
                            eoi = buf.find(b"\xff\xd9", 2)
                            if eoi < 0:
                                break
                            jpg = bytes(buf[: eoi + 2])
                            del buf[: eoi + 2]
                            await queue.put(jpg)
                else:
                    while True:
                        chunk = await stdout.read(32768)
                        if not chunk:
                            break
                        await queue.put(chunk)
            except asyncio.CancelledError:
                raise
            finally:
                await queue.put(None)

        async def _pump_stdin(first_frame: MediaFrame, stdin: asyncio.StreamWriter) -> None:
            try:
                stdin.write(first_frame.data)
                await stdin.drain()
                if on_video_frame:
                    on_video_frame(first_frame)
                async for frame in frame_iter:
                    if frame.kind == "audio":
                        if on_video_frame:
                            on_video_frame(frame)
                        continue
                    if frame.kind not in ("video_i", "video_p"):
                        continue
                    if on_video_frame:
                        on_video_frame(frame)
                    if stdin.is_closing():
                        break
                    stdin.write(frame.data)
                    await stdin.drain()
            except (asyncio.CancelledError, BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with suppress(Exception):
                    stdin.close()
                    await stdin.wait_closed()

        try:
            # Wait for the first I-frame (or first video frame) to detect H.264 vs H.265 accurately
            first_frame: MediaFrame | None = None
            async for frame in frame_iter:
                if frame.kind == "video_i":
                    first_frame = frame
                    break
                if frame.kind == "video_p" and first_frame is None:
                    first_frame = frame
                    break

            if first_frame is None:
                return

            codec = first_frame.codec
            cmd = self._build_ffmpeg_cmd(codec)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            assert proc.stdin is not None and proc.stdout is not None
            reader_task = asyncio.create_task(_pump_stdout(proc.stdout))
            writer_task = asyncio.create_task(_pump_stdin(first_frame, proc.stdin))

            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
        finally:
            if writer_task:
                writer_task.cancel()
                with suppress(asyncio.CancelledError):
                    await writer_task
            if reader_task:
                reader_task.cancel()
                with suppress(asyncio.CancelledError):
                    await reader_task
            if proc and proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.terminate()
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        proc.kill()
