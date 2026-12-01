"""DVRIP binary packet framing, Sofia MD5 password hashing, and media frame demuxer."""

from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from typing import Any

from .constants import (
    DVRIP_HEAD,
    DVRIP_HEADER_SIZE,
    DVRIP_VERSION,
    MEDIA_MAGIC_AUDIO,
    MEDIA_MAGIC_IFRAME,
    MEDIA_MAGIC_INFO,
    MEDIA_MAGIC_JPEG,
    MEDIA_MAGIC_PFRAME,
)

# 20-byte DVRIP header:
#   B  head (0xFF)
#   B  version (0x00/0x01)
#   2x reserved (0x00, 0x00)
#   I  session_id
#   I  sequence
#   B  total_packets
#   B  current_packet
#   H  msg_id
#   I  data_len
HEADER_STRUCT = struct.Struct("<BB2xIIBBHI")

_SOFIA_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def sofia_hash(password: str) -> str:
    """Compute Xiongmai/Sofia 8-character MD5 password hash.

    Matches XNetSDK.dll / NetSdk.dll EncryptType='MD5' authentication.
    """
    digest = hashlib.md5(password.encode("utf-8")).digest()
    chars: list[str] = []
    for i in range(8):
        n = (digest[2 * i] + digest[2 * i + 1]) % 62
        chars.append(_SOFIA_CHARS[n])
    return "".join(chars)


@dataclass
class DVRIPPacket:
    msg_id: int
    payload: bytes
    session_id: int = 0
    sequence: int = 0
    total_packets: int = 0
    current_packet: int = 0
    version: int = DVRIP_VERSION

    def json(self) -> dict[str, Any]:
        text = self.payload.rstrip(b"\x00\r\n ").decode("utf-8", errors="replace")
        if not text:
            return {}
        return json.loads(text)


def encode_packet(
    msg_id: int,
    payload: bytes | dict[str, Any] | str,
    session_id: int = 0,
    sequence: int = 0,
    total_packets: int = 0,
    current_packet: int = 0,
    version: int = DVRIP_VERSION,
) -> bytes:
    """Encode a DVRIP message into wire bytes (20-byte header + payload)."""
    if isinstance(payload, dict):
        # Xiongmai firmware expects trailing newline + null byte on JSON commands
        raw = (json.dumps(payload, separators=(",", ":")) + "\n\x00").encode("utf-8")
    elif isinstance(payload, str):
        raw = (payload + "\x00").encode("utf-8")
    else:
        raw = payload

    header = HEADER_STRUCT.pack(
        DVRIP_HEAD,
        version,
        session_id & 0xFFFFFFFF,
        sequence & 0xFFFFFFFF,
        total_packets & 0xFF,
        current_packet & 0xFF,
        msg_id & 0xFFFF,
        len(raw),
    )
    return header + raw


def decode_packet_header(header_bytes: bytes) -> tuple[int, int, int, int, int, int, int]:
    """Decode a 20-byte DVRIP header.

    Returns (version, session_id, sequence, total_packets, current_packet, msg_id, data_len).
    """
    if len(header_bytes) != DVRIP_HEADER_SIZE:
        raise ValueError(f"Expected {DVRIP_HEADER_SIZE} header bytes, got {len(header_bytes)}")
    head, version, session_id, sequence, total_pkts, cur_pkt, msg_id, data_len = HEADER_STRUCT.unpack(
        header_bytes
    )
    if head != DVRIP_HEAD:
        raise ValueError(f"Invalid DVRIP header magic: 0x{head:02x} (expected 0x{DVRIP_HEAD:02x})")
    return version, session_id, sequence, total_pkts, cur_pkt, msg_id, data_len


def parse_session_id(value: str | int | None) -> int:
    """Parse SessionID returned in JSON (e.g. '0x0000001A' or 26) to int."""
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    s = str(value).strip()
    if s.lower().startswith("0x"):
        return int(s, 16)
    return int(s) if s else 0


def format_session_id(session_id: int) -> str:
    return f"0x{session_id:08X}"


@dataclass
class MediaFrame:
    """A demuxed video or audio frame extracted from Xiongmai media packets."""

    kind: str  # "video_i", "video_p", "audio", "jpeg", "info"
    codec: str  # "h264", "h265", "g711a", "jpeg", "unknown"
    data: bytes
    width: int = 0
    height: int = 0
    fps: int = 0
    timestamp: int = 0


class MediaDemuxer:
    """Streaming demuxer for Xiongmai proprietary media frame headers.

    Replaces the frame-unwrapping stage of H264Play.dll / StreamReader.dll.
    Handles arbitrary chunk boundaries across TCP DVRIP media packets.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.video_codec: str = "h264"
        self.width: int = 0
        self.height: int = 0
        self.fps: int = 0

    def feed(self, chunk: bytes) -> list[MediaFrame]:
        """Feed raw bytes from DVRIP MONITOR_DATA/PLAY_DATA and return complete frames."""
        if not chunk:
            return []
        self._buf.extend(chunk)
        frames: list[MediaFrame] = []

        while len(self._buf) >= 8:
            # Find next 0x00 0x00 0x01 start code matching Xiongmai frame markers
            idx = self._find_next_magic()
            if idx < 0:
                # Keep last 3 bytes in case a magic header splits across packets
                if len(self._buf) > 3:
                    del self._buf[:-3]
                break
            if idx > 0:
                del self._buf[:idx]

            if len(self._buf) < 8:
                break

            magic = bytes(self._buf[:4])

            if magic == MEDIA_MAGIC_IFRAME:
                # 16-byte header:
                #   0..3  00 00 01 FC
                #   4     codec/flags (low nibble: 2=H264, 3=H265; or high nibble flags)
                #   5     fps
                #   6     width // 8
                #   7     height // 8
                #   8..11 timestamp (uint32 LE)
                #   12..15 payload_len (uint32 LE)
                if len(self._buf) < 16:
                    break
                codec_byte = self._buf[4]
                fps = self._buf[5]
                width = self._buf[6] * 8
                height = self._buf[7] * 8
                timestamp, payload_len = struct.unpack_from("<II", self._buf, 8)
                if payload_len > 4 * 1024 * 1024:
                    # Corrupted sync; skip past this magic
                    del self._buf[:4]
                    continue
                if len(self._buf) < 16 + payload_len:
                    break
                payload = bytes(self._buf[16 : 16 + payload_len])
                del self._buf[: 16 + payload_len]

                codec = self._detect_video_codec(codec_byte, payload)
                self.video_codec = codec
                if width:
                    self.width = width
                if height:
                    self.height = height
                if fps:
                    self.fps = fps
                frames.append(
                    MediaFrame(
                        kind="video_i",
                        codec=codec,
                        data=payload,
                        width=self.width,
                        height=self.height,
                        fps=self.fps,
                        timestamp=timestamp,
                    )
                )

            elif magic == MEDIA_MAGIC_PFRAME:
                # 8-byte header: 00 00 01 FD + uint32 LE payload_len
                payload_len = struct.unpack_from("<I", self._buf, 4)[0]
                if payload_len > 4 * 1024 * 1024:
                    del self._buf[:4]
                    continue
                if len(self._buf) < 8 + payload_len:
                    break
                payload = bytes(self._buf[8 : 8 + payload_len])
                del self._buf[: 8 + payload_len]
                frames.append(
                    MediaFrame(
                        kind="video_p",
                        codec=self.video_codec,
                        data=payload,
                        width=self.width,
                        height=self.height,
                        fps=self.fps,
                    )
                )

            elif magic == MEDIA_MAGIC_AUDIO:
                # 8-byte header: 00 00 01 FA + uint8 audio_type + uint8 sample_rate + uint16 LE payload_len
                payload_len = struct.unpack_from("<H", self._buf, 6)[0]
                if payload_len > 65535:
                    del self._buf[:4]
                    continue
                if len(self._buf) < 8 + payload_len:
                    break
                payload = bytes(self._buf[8 : 8 + payload_len])
                del self._buf[: 8 + payload_len]
                frames.append(MediaFrame(kind="audio", codec="g711a", data=payload))

            elif magic == MEDIA_MAGIC_JPEG:
                payload_len = struct.unpack_from("<I", self._buf, 4)[0]
                if payload_len > 4 * 1024 * 1024:
                    del self._buf[:4]
                    continue
                if len(self._buf) < 8 + payload_len:
                    break
                payload = bytes(self._buf[8 : 8 + payload_len])
                del self._buf[: 8 + payload_len]
                frames.append(MediaFrame(kind="jpeg", codec="jpeg", data=payload))

            elif magic == MEDIA_MAGIC_INFO:
                # 8-byte header: 00 00 01 F9 + uint16 subtype + uint16 len (or uint32 len)
                payload_len = struct.unpack_from("<H", self._buf, 6)[0]
                if len(self._buf) < 8 + payload_len:
                    break
                payload = bytes(self._buf[8 : 8 + payload_len])
                del self._buf[: 8 + payload_len]
                frames.append(MediaFrame(kind="info", codec="unknown", data=payload))

            else:
                del self._buf[:4]

        return frames

    def _find_next_magic(self) -> int:
        buf = self._buf
        pos = 0
        limit = len(buf) - 3
        while pos < limit:
            idx = buf.find(b"\x00\x00\x01", pos)
            if idx < 0 or idx + 3 >= len(buf):
                return -1
            if buf[idx + 3] in (0xFC, 0xFD, 0xFE, 0xFA, 0xF9):
                return idx
            pos = idx + 1
        return -1

    @staticmethod
    def _detect_video_codec(codec_byte: int, payload: bytes) -> str:
        # Check Annex-B NAL unit header directly when present (most reliable across firmware)
        nal_pos = payload.find(b"\x00\x00\x00\x01")
        if nal_pos >= 0 and nal_pos + 4 < len(payload):
            nal = payload[nal_pos + 4]
            # H.265 VPS (32), SPS (33), PPS (34): (nal >> 1) & 0x3F in {32, 33, 34}
            hevc_type = (nal >> 1) & 0x3F
            if hevc_type in (32, 33, 34) and (nal & 0x80) == 0:
                return "h265"
            # H.264 SPS (7), PPS (8), IDR (5)
            avc_type = nal & 0x1F
            if avc_type in (5, 7, 8):
                return "h264"
        # Fallback to Xiongmai codec_byte convention (0x03 / 0x0C often indicates H.265)
        if (codec_byte & 0x0F) in (3, 12):
            return "h265"
        return "h264"


def wrap_g711a_talk_frame(g711a_payload: bytes) -> bytes:
    """Wrap raw G.711A 8kHz mono bytes with Xiongmai's 8-byte audio header."""
    # 00 00 01 FA + audio_type=0x0E (G.711A) + sample_rate=0x02 (8kHz) + uint16 LE length
    return MEDIA_MAGIC_AUDIO + struct.pack("<BBH", 0x0E, 0x02, len(g711a_payload)) + g711a_payload
