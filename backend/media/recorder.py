"""Local MP4 recording manager and JPEG snapshot capture using FFmpeg."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .ffmpeg_utils import resolve_ffmpeg_binary


async def capture_jpeg_snapshot(
    raw_annexb: bytes,
    output_path: Path | None = None,
    codec: str = "h264",
    ffmpeg_path: str = "",
) -> bytes:
    """Decode a single JPEG frame from raw Annex-B H.264/H.265 keyframe bytes."""
    ffmpeg_bin = resolve_ffmpeg_binary(ffmpeg_path)
    in_fmt = "hevc" if codec == "h265" else "h264"
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        in_fmt,
        "-i",
        "pipe:0",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-q:v",
        "3",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(proc.communicate(raw_annexb), timeout=8.0)
    if not stdout:
        err = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Failed to decode JPEG snapshot: {err or 'empty output'}")
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(stdout)
    return stdout


async def remux_h264_to_mp4(
    raw_annexb: bytes,
    output_path: Path,
    codec: str = "h264",
    ffmpeg_path: str = "",
) -> Path:
    """Remux raw Annex-B bytes into a standard playable .mp4 file."""
    ffmpeg_bin = resolve_ffmpeg_binary(ffmpeg_path)
    in_fmt = "hevc" if codec == "h265" else "h264"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        in_fmt,
        "-i",
        "pipe:0",
        "-c:v",
        "copy",
        "-movflags",
        "+faststart",
        str(output_path),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await asyncio.wait_for(proc.communicate(raw_annexb), timeout=30.0)
    if proc.returncode != 0 or not output_path.exists():
        err = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg MP4 remux failed: {err}")
    return output_path


@dataclass
class ActiveRecording:
    key: str
    device_id: str
    channel: int
    file_path: Path
    codec: str
    started_at: str
    proc: asyncio.subprocess.Process
    bytes_written: int = 0


class RecordingManager:
    """Manages active local MP4 recordings piped live to FFmpeg."""

    def __init__(self, recordings_dir: Path, ffmpeg_path: str = "") -> None:
        self.recordings_dir = recordings_dir
        self.ffmpeg_path = ffmpeg_path
        self._active: dict[str, ActiveRecording] = {}

    @staticmethod
    def _key(device_id: str, channel: int) -> str:
        return f"{device_id}:ch{channel}"

    def is_recording(self, device_id: str, channel: int) -> bool:
        return self._key(device_id, channel) in self._active

    def list_active(self) -> list[dict[str, object]]:
        return [
            {
                "device_id": r.device_id,
                "channel": r.channel,
                "file_path": str(r.file_path),
                "filename": r.file_path.name,
                "started_at": r.started_at,
                "bytes_written": r.bytes_written,
            }
            for r in self._active.values()
        ]

    async def start(self, device_id: str, channel: int, codec: str = "h264") -> ActiveRecording:
        key = self._key(device_id, channel)
        if key in self._active:
            return self._active[key]

        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_file = self.recordings_dir / f"{device_id}_ch{channel + 1}_{stamp}.mp4"
        ffmpeg_bin = resolve_ffmpeg_binary(self.ffmpeg_path)
        in_fmt = "hevc" if codec == "h265" else "h264"

        proc = await asyncio.create_subprocess_exec(
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            in_fmt,
            "-i",
            "pipe:0",
            "-c:v",
            "copy",
            "-movflags",
            "frag_keyframe+empty_moov",
            str(out_file),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        rec = ActiveRecording(
            key=key,
            device_id=device_id,
            channel=channel,
            file_path=out_file,
            codec=codec,
            started_at=datetime.now().isoformat(timespec="seconds"),
            proc=proc,
        )
        self._active[key] = rec
        return rec

    def write_frame(self, device_id: str, channel: int, data: bytes) -> None:
        rec = self._active.get(self._key(device_id, channel))
        if not rec or not rec.proc.stdin or rec.proc.stdin.is_closing():
            return
        with suppress(Exception):
            rec.proc.stdin.write(data)
            rec.bytes_written += len(data)

    async def stop(self, device_id: str, channel: int) -> dict[str, object] | None:
        rec = self._active.pop(self._key(device_id, channel), None)
        if not rec:
            return None
        if rec.proc.stdin and not rec.proc.stdin.is_closing():
            with suppress(Exception):
                rec.proc.stdin.close()
                await rec.proc.stdin.wait_closed()
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(rec.proc.wait(), timeout=5.0)
        if rec.proc.returncode is None:
            with suppress(ProcessLookupError):
                rec.proc.terminate()
        size = rec.file_path.stat().st_size if rec.file_path.exists() else 0
        return {
            "device_id": rec.device_id,
            "channel": rec.channel,
            "file_path": str(rec.file_path),
            "filename": rec.file_path.name,
            "size_bytes": size,
        }

    async def stop_all(self) -> None:
        for rec in list(self._active.values()):
            await self.stop(rec.device_id, rec.channel)
