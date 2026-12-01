"""Locate FFmpeg binary: explicit config -> system PATH -> imageio-ffmpeg fallback."""

from __future__ import annotations

import shutil
from pathlib import Path


def resolve_ffmpeg_binary(configured_path: str = "") -> str:
    """Return path to an executable FFmpeg binary or raise FileNotFoundError."""
    if configured_path:
        p = Path(configured_path).expanduser()
        if p.exists():
            return str(p)

    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return sys_ffmpeg

    try:
        import imageio_ffmpeg  # type: ignore

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).exists():
            return bundled
    except Exception:
        pass

    raise FileNotFoundError(
        "FFmpeg not found. Install it with 'sudo apt install ffmpeg' or install 'imageio-ffmpeg' in .venv."
    )
