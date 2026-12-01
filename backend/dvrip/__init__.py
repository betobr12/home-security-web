"""Pure-Python async Xiongmai / JFTech DVRIP (Sofia) protocol implementation."""

from .client import DVRIPClient, DVRIPError
from .discovery import DiscoveredDevice, discover_devices
from .protocol import (
    DVRIPPacket,
    MediaDemuxer,
    MediaFrame,
    decode_packet_header,
    encode_packet,
    sofia_hash,
)

__all__ = [
    "DVRIPClient",
    "DVRIPError",
    "DVRIPPacket",
    "DiscoveredDevice",
    "MediaDemuxer",
    "MediaFrame",
    "decode_packet_header",
    "discover_devices",
    "encode_packet",
    "sofia_hash",
]
