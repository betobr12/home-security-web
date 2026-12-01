"""FFmpeg media pipeline for live MSE/MJPEG streaming, recording, snapshots, and two-way audio."""

from .audio import alaw_to_pcm16, pcm16_to_alaw
from .ffmpeg_utils import resolve_ffmpeg_binary
from .recorder import RecordingManager, capture_jpeg_snapshot, remux_h264_to_mp4
from .streamer import MediaStreamer

__all__ = [
    "MediaStreamer",
    "RecordingManager",
    "alaw_to_pcm16",
    "capture_jpeg_snapshot",
    "pcm16_to_alaw",
    "remux_h264_to_mp4",
    "resolve_ffmpeg_binary",
]
