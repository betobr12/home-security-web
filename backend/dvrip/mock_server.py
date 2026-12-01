"""Built-in async Mock Xiongmai DVRIP server for offline development and automated tests."""

from __future__ import annotations

import asyncio
import base64
import struct
from contextlib import suppress
from datetime import datetime
from typing import Any

from .constants import (
    DVRIP_HEADER_SIZE,
    MEDIA_MAGIC_IFRAME,
    MEDIA_MAGIC_PFRAME,
    MsgID,
)
from .protocol import (
    decode_packet_header,
    encode_packet,
    format_session_id,
    parse_session_id,
    sofia_hash,
)

# Real FFmpeg-encoded 64x64 H.264 Baseline Annex-B I-frame (SPS + PPS + IDR) for full FFmpeg/MSE testing
_SAMPLE_H264_IFRAME = base64.b64decode(
    "AAAAAWdCwArZBCbARAAAAwAEAAADAMg8SJkgAAAAAWjLg8sgAAABBgX//1/cRem95tlIt5Ys2CDZI+7veDI2NCAtIGNvcmUgMTY1IC0gSC4yNjQvTVBFRy00IEFWQyBjb2RlYyAtIENvcHlsZWZ0IDIwMDMtMjAyNSAtIGh0dHA6Ly93d3cudmlkZW9sYW4ub3JnL3gyNjQuaHRtbCAtIG9wdGlvbnM6IGNhYmFjPTAgcmVmPTMgZGVibG9jaz0xOjA6MCBhbmFseXNlPTB4MToweDExMSBtZT1oZXggc3VibWU9NyBwc3k9MSBwc3lfcmQ9MS4wMDowLjAwIG1peGVkX3JlZj0xIG1lX3JhbmdlPTE2IGNocm9tYV9tZT0xIHRyZWxsaXM9MSA4eDhkY3Q9MCBjcW09MCBkZWFkem9uZT0yMSwxMSBmYXN0X3Bza2lwPTEgY2hyb21hX3FwX29mZnNldD0tMiB0aHJlYWRzPTIgbG9va2FoZWFkX3RocmVhZHM9MSBzbGljZWRfdGhyZWFkcz0wIG5yPTAgZGVjaW1hdGU9MSBpbnRlcmxhY2VkPTAgYmx1cmF5X2NvbXBhdD0wIGNvbnN0cmFpbmVkX2ludHJhPTAgYmZyYW1lcz0wIHdlaWdodHA9MCBrZXlpbnQ9MjUwIGtleWludF9taW49MjUgc2NlbmVjdXQ9NDAgaW50cmFfcmVmcmVzaD0wIHJjX2xvb2thaGVhZD00MCByYz1jcmYgbWJ0cmVlPTEgY3JmPTIzLjAgcWNvbXA9MC42MCBxcG1pbj0wIHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlvPTEuNDAgYXE9MToxLjAwAIAAAAFliIQK8RigACenHAAEviOAAILsnJydddddddddddde"
)
_SAMPLE_H264_PFRAME = _SAMPLE_H264_IFRAME


def wrap_mock_iframe(nal_bytes: bytes, width: int = 320, height: int = 240, fps: int = 15, ts: int = 0) -> bytes:
    header = MEDIA_MAGIC_IFRAME + struct.pack(
        "<BBBBII",
        0x02,  # H.264
        fps & 0xFF,
        (width // 8) & 0xFF,
        (height // 8) & 0xFF,
        ts & 0xFFFFFFFF,
        len(nal_bytes),
    )
    return header + nal_bytes


def wrap_mock_pframe(nal_bytes: bytes) -> bytes:
    return MEDIA_MAGIC_PFRAME + struct.pack("<I", len(nal_bytes)) + nal_bytes


class MockDVRIPServer:
    """In-process async TCP server emulating a Xiongmai/XMeye 4-channel DVR."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        username: str = "admin",
        password: str = "123456",
        channels: int = 4,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.channels = channels
        self._server: asyncio.AbstractServer | None = None
        self._session_counter = 0x10
        self._media_writers: dict[int, asyncio.StreamWriter] = {}
        self._stream_tasks: dict[int, asyncio.Task[None]] = {}
        self.ptz_log: list[dict[str, Any]] = []
        self.talk_bytes_received: int = 0
        self.reboot_count: int = 0

        self.configs: dict[str, Any] = {
            "General.General": {
                "AutoLogout": 0,
                "FontSize": 0,
                "LocalNo": 8,
                "MachineName": "MockXM-DVR",
                "OverWrite": "OverWrite",
                "ScreenAutoShutdown": 10,
                "ScreenSaveTime": 0,
                "VideoOutPut": "Auto",
            },
            "NetWork.NetCommon": {
                "GateWay": "0x0101A8C0",
                "HostIP": "0x6401A8C0",
                "HostName": "MockXM-DVR",
                "HttpPort": 80,
                "MAC": "00:12:34:56:78:9A",
                "MaxBps": 0,
                "MonMode": "TCP",
                "SSLPort": 8443,
                "Submask": "0x00FFFFFF",
                "TCPMaxConn": 10,
                "TCPPort": 34567,
                "TransferPlan": "AutoAdapt",
                "UDPPort": 34568,
            },
            "Simplify.Encode": [
                {
                    "ExtraFormat": {
                        "AudioEnable": False,
                        "Video": {
                            "BitRate": 256,
                            "BitRateControl": "CBR",
                            "Compression": "H.264",
                            "FPS": 15,
                            "GOP": 2,
                            "Quality": 3,
                            "Resolution": "D1",
                        },
                        "VideoEnable": True,
                    },
                    "MainFormat": {
                        "AudioEnable": True,
                        "Video": {
                            "BitRate": 2048,
                            "BitRateControl": "CBR",
                            "Compression": "H.264",
                            "FPS": 25,
                            "GOP": 2,
                            "Quality": 4,
                            "Resolution": "1080P",
                        },
                        "VideoEnable": True,
                    },
                }
                for _ in range(channels)
            ],
            "Detect.MotionDetect": [
                {"Enable": True, "Level": 3, "EventHandler": {"RecordEnable": True, "SnapEnable": True}}
                for _ in range(channels)
            ],
        }

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        sock = self._server.sockets[0]
        self.port = sock.getsockname()[1]
        return self.port

    async def stop(self) -> None:
        for t in list(self._stream_tasks.values()):
            t.cancel()
        self._stream_tasks.clear()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        session_id = 0
        try:
            while True:
                header = await reader.readexactly(DVRIP_HEADER_SIZE)
                _, sid, seq, _, _, msg_id, data_len = decode_packet_header(header)
                payload = await reader.readexactly(data_len)

                if msg_id == MsgID.TALK_CU_PU_DATA:
                    self.talk_bytes_received += len(payload)
                    continue

                text = payload.rstrip(b"\x00\r\n ").decode("utf-8", errors="replace")
                req = {}
                if text:
                    import json

                    req = json.loads(text)

                if msg_id == MsgID.LOGIN_REQ:
                    user = req.get("UserName", "")
                    pwd = req.get("PassWord", "")
                    valid_pwds = {sofia_hash(self.password), self.password}
                    if user == self.username and pwd in valid_pwds:
                        self._session_counter += 1
                        session_id = self._session_counter
                        rsp = {
                            "AliveInterval": 20,
                            "ChannelNum": self.channels,
                            "DeviceType": "DVR",
                            "ExtraChannel": 0,
                            "Ret": 100,
                            "SessionID": format_session_id(session_id),
                        }
                    else:
                        rsp = {"Ret": 106, "SessionID": "0x00000000"}
                    writer.write(encode_packet(MsgID.LOGIN_RSP, rsp, session_id, seq))
                    await writer.drain()

                elif msg_id == MsgID.LOGOUT_REQ:
                    writer.write(encode_packet(MsgID.LOGOUT_RSP, {"Ret": 100}, sid, seq))
                    await writer.drain()
                    break

                elif msg_id == MsgID.KEEPALIVE_REQ:
                    writer.write(encode_packet(MsgID.KEEPALIVE_RSP, {"Name": "KeepAlive", "Ret": 100}, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.SYSINFO_REQ:
                    name = req.get("Name", "SystemInfo")
                    if name == "StorageInfo":
                        rsp = {
                            "Name": "StorageInfo",
                            "Ret": 100,
                            "StorageInfo": [
                                {
                                    "PartNumber": 1,
                                    "Partition": [
                                        {
                                            "RemainSpace": "0x00040000",
                                            "Status": 0,
                                            "TotalSpace": "0x00080000",
                                        }
                                    ],
                                }
                            ],
                        }
                    else:
                        rsp = {
                            "Name": "SystemInfo",
                            "Ret": 100,
                            "SystemInfo": {
                                "AlarmInChannel": 4,
                                "AlarmOutChannel": 1,
                                "BuildTime": "2026-09-15 04:15:52",
                                "DeviceModel": "MockXM-4CH",
                                "HardWare": "MBD6504T-EL",
                                "SerialNo": "MOCK1234567890AB",
                                "SoftWareVersion": "V4.03.R11.00000001.10010",
                                "VideoInChannel": self.channels,
                            },
                        }
                    writer.write(encode_packet(MsgID.SYSINFO_RSP, rsp, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.ABILITY_GET:
                    name = req.get("Name", "SystemFunction")
                    rsp = {
                        "Name": name,
                        "Ret": 100,
                        name: {"NetServerFunction": {"NetRTSP": True}, "OtherFunction": {"SupportPTZTour": True}},
                    }
                    writer.write(encode_packet(MsgID.ABILITY_GET_RSP, rsp, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.CONFIG_GET:
                    name = req.get("Name", "")
                    val = self.configs.get(name, {})
                    rsp = {"Name": name, "Ret": 100, name: val}
                    writer.write(encode_packet(MsgID.CONFIG_GET_RSP, rsp, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.CONFIG_SET:
                    name = req.get("Name", "")
                    if name in req:
                        self.configs[name] = req[name]
                    writer.write(encode_packet(MsgID.CONFIG_SET_RSP, {"Name": name, "Ret": 100}, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.USERS_GET:
                    rsp = {
                        "Name": "Users",
                        "Ret": 100,
                        "Users": [
                            {"Name": "admin", "Group": "admin", "Sharable": True, "Reserved": True},
                            {"Name": "viewer", "Group": "user", "Sharable": True, "Reserved": False},
                        ],
                    }
                    writer.write(encode_packet(MsgID.USERS_GET_RSP, rsp, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.GROUPS_GET:
                    rsp = {
                        "Name": "Groups",
                        "Ret": 100,
                        "Groups": [
                            {"Name": "admin", "AuthorityList": ["All"]},
                            {"Name": "user", "AuthorityList": ["Monitor_01", "Replay_01"]},
                        ],
                    }
                    writer.write(encode_packet(MsgID.GROUPS_GET_RSP, rsp, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.TIMEQUERY_REQ:
                    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    writer.write(
                        encode_packet(MsgID.TIMEQUERY_RSP, {"Name": "OPTimeQuery", "OPTimeQuery": now, "Ret": 100}, sid, seq)
                    )
                    await writer.drain()

                elif msg_id == MsgID.SYSMANAGER_REQ:
                    self.reboot_count += 1
                    writer.write(encode_packet(MsgID.SYSMANAGER_RSP, {"Name": "OPMachine", "Ret": 100}, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.PTZ_REQ:
                    self.ptz_log.append(req.get("OPPTZControl", {}))
                    writer.write(encode_packet(MsgID.PTZ_RSP, {"Name": "OPPTZControl", "Ret": 100}, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.FILESEARCH_REQ:
                    q = req.get("OPFileQuery", {})
                    day = str(q.get("BeginTime", "2026-12-01 00:00:00"))[:10]
                    ch = int(q.get("Channel", 0))
                    files = [
                        {
                            "BeginTime": f"{day} 08:00:00",
                            "EndTime": f"{day} 08:30:00",
                            "FileLength": "0x00100000",
                            "FileName": f"/idea0/{day}/08.00.00-08.30.00[R][@ch{ch}][0].h264",
                            "SerialNo": 1,
                        },
                        {
                            "BeginTime": f"{day} 12:15:00",
                            "EndTime": f"{day} 12:25:00",
                            "FileLength": "0x00080000",
                            "FileName": f"/idea0/{day}/12.15.00-12.25.00[M][@ch{ch}][0].h264",
                            "SerialNo": 2,
                        },
                    ]
                    writer.write(
                        encode_packet(MsgID.FILESEARCH_RSP, {"Name": "OPFileQuery", "OPFileQuery": files, "Ret": 100}, sid, seq)
                    )
                    await writer.drain()

                elif msg_id in (MsgID.MONITOR_CLAIM, MsgID.PLAY_CLAIM, MsgID.TALK_CLAIM):
                    claim_sid = sid or parse_session_id(req.get("SessionID"))
                    self._media_writers[claim_sid] = writer
                    rsp_id = msg_id + 1
                    writer.write(encode_packet(rsp_id, {"Name": req.get("Name", ""), "Ret": 100}, claim_sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.MONITOR_REQ:
                    action = req.get("OPMonitor", {}).get("Action", "")
                    writer.write(encode_packet(MsgID.MONITOR_RSP, {"Name": "OPMonitor", "Ret": 100}, sid, seq))
                    await writer.drain()
                    if action == "Start" and sid in self._media_writers:
                        self._start_media_feed(sid, MsgID.MONITOR_DATA, count=0)
                    elif action == "Stop":
                        self._stop_media_feed(sid)

                elif msg_id == MsgID.PLAY_REQ:
                    action = req.get("OPPlayBack", {}).get("Action", "")
                    writer.write(encode_packet(MsgID.PLAY_RSP, {"Name": "OPPlayBack", "Ret": 100}, sid, seq))
                    await writer.drain()
                    if action in ("Start", "DownloadStart") and sid in self._media_writers:
                        self._start_media_feed(sid, MsgID.PLAY_DATA, count=6)
                    elif action in ("Stop", "DownloadStop"):
                        self._stop_media_feed(sid)

                elif msg_id == MsgID.TALK_REQ:
                    writer.write(encode_packet(MsgID.TALK_RSP, {"Name": "OPTalk", "Ret": 100}, sid, seq))
                    await writer.drain()

                elif msg_id == MsgID.GUARD_REQ:
                    writer.write(encode_packet(MsgID.GUARD_RSP, {"Ret": 100}, sid, seq))
                    await writer.drain()
                    # Send one sample alarm notification asynchronously
                    alarm_evt = {
                        "Name": "AlarmInfo",
                        "AlarmInfo": {
                            "Channel": 0,
                            "Event": "VideoMotion",
                            "StartTime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "Status": "Start",
                        },
                    }
                    writer.write(encode_packet(MsgID.ALARM_REQ, alarm_evt, sid, seq + 1))
                    await writer.drain()

                elif msg_id == MsgID.UNGUARD_REQ:
                    writer.write(encode_packet(MsgID.UNGUARD_RSP, {"Ret": 100}, sid, seq))
                    await writer.drain()

                else:
                    writer.write(encode_packet(msg_id + 1, {"Ret": 100}, sid, seq))
                    await writer.drain()

        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            if session_id:
                self._stop_media_feed(session_id)
            with suppress(Exception):
                writer.close()
                await writer.wait_closed()

    def _start_media_feed(self, sid: int, data_msg_id: int, count: int = 0) -> None:
        self._stop_media_feed(sid)
        media_writer = self._media_writers.get(sid)
        if not media_writer:
            return

        async def _feed() -> None:
            seq = 0
            try:
                while count == 0 or seq < count:
                    if media_writer.is_closing():
                        break
                    if seq % 5 == 0:
                        raw = wrap_mock_iframe(_SAMPLE_H264_IFRAME, ts=seq * 40)
                    else:
                        raw = wrap_mock_pframe(_SAMPLE_H264_PFRAME)
                    media_writer.write(encode_packet(data_msg_id, raw, sid, seq))
                    await media_writer.drain()
                    seq += 1
                    await asyncio.sleep(0.03)
                if count > 0 and not media_writer.is_closing():
                    media_writer.write(encode_packet(MsgID.PLAY_EOF, b"", sid, seq))
                    await media_writer.drain()
            except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError):
                pass

        self._stream_tasks[sid] = asyncio.create_task(_feed())

    def _stop_media_feed(self, sid: int) -> None:
        t = self._stream_tasks.pop(sid, None)
        if t:
            t.cancel()
