"""UDP Port 34569 LAN discovery for Xiongmai / JFTech DVRs, NVRs, and IP cameras."""

from __future__ import annotations

import asyncio
import json
import socket
import struct
from dataclasses import asdict, dataclass
from typing import Any

from .constants import DVRIP_HEADER_SIZE, MsgID
from .protocol import decode_packet_header, encode_packet


@dataclass
class DiscoveredDevice:
    host: str
    tcp_port: int = 34567
    http_port: int = 80
    mac: str = ""
    host_name: str = ""
    serial: str = ""
    gateway: str = ""
    netmask: str = ""
    raw: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _hex_ip_to_dotted(value: str) -> str:
    """Convert Xiongmai little-endian hex IP string (e.g. '0x6501A8C0') to '192.168.1.101'."""
    s = str(value).strip()
    if "." in s:
        return s
    try:
        num = int(s, 16)
        return socket.inet_ntoa(struct.pack("<I", num & 0xFFFFFFFF))
    except Exception:
        return s


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, results: dict[str, DiscoveredDevice]) -> None:
        self.results = results

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if len(data) < DVRIP_HEADER_SIZE:
            return
        try:
            _, _, _, _, _, msg_id, data_len = decode_packet_header(data[:DVRIP_HEADER_SIZE])
            if msg_id != MsgID.IPSEARCH_RSP:
                return
            body = data[DVRIP_HEADER_SIZE : DVRIP_HEADER_SIZE + data_len]
            text = body.rstrip(b"\x00\r\n ").decode("utf-8", errors="replace")
            parsed = json.loads(text)
            net = parsed.get("NetWork.NetCommon", parsed)
            ip = _hex_ip_to_dotted(net.get("HostIP", addr[0]))
            if not ip or ip == "0.0.0.0":
                ip = addr[0]
            dev = DiscoveredDevice(
                host=ip,
                tcp_port=int(net.get("TCPPort", 34567) or 34567),
                http_port=int(net.get("HttpPort", 80) or 80),
                mac=str(net.get("MAC", "")),
                host_name=str(net.get("HostName", f"Camera {ip}")),
                serial=str(net.get("SN", "")),
                gateway=_hex_ip_to_dotted(net.get("GateWay", "")),
                netmask=_hex_ip_to_dotted(net.get("Submask", "")),
                raw=parsed,
            )
            key = dev.mac or f"{dev.host}:{dev.tcp_port}"
            self.results[key] = dev
        except Exception:
            return


async def discover_devices(
    timeout: float = 2.5,
    discovery_port: int = 34569,
) -> list[DiscoveredDevice]:
    """Broadcast Xiongmai IPSEARCH_REQ (1530) on UDP port 34569 and collect responses."""
    results: dict[str, DiscoveredDevice] = {}
    loop = asyncio.get_running_loop()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", discovery_port))
    except OSError:
        # If port 34569 is already bound on this host, bind ephemeral port and send to 34569
        sock.bind(("0.0.0.0", 0))
    sock.setblocking(False)

    transport, _ = await loop.create_datagram_endpoint(
        lambda: _DiscoveryProtocol(results),
        sock=sock,
    )
    try:
        probe = encode_packet(MsgID.IPSEARCH_REQ, b"", session_id=0, sequence=0)
        for _ in range(2):
            transport.sendto(probe, ("255.255.255.255", discovery_port))
            await asyncio.sleep(timeout / 2)
    finally:
        transport.close()

    return sorted(results.values(), key=lambda d: d.host)
