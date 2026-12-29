"""Pure-Python asynchronous Xiongmai / JFTech DVRIP (TCP 34567) client."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import suppress
from typing import Any, AsyncIterator, Callable

from .constants import DVRIP_HEADER_SIZE, PTZ_COMMANDS, RET_CODES, MsgID
from .protocol import (
    DVRIPPacket,
    MediaDemuxer,
    MediaFrame,
    decode_packet_header,
    encode_packet,
    format_session_id,
    parse_session_id,
    sofia_hash,
    wrap_g711a_talk_frame,
)

logger = logging.getLogger(__name__)

DebugCallback = Callable[[dict[str, Any]], None]


class DVRIPError(RuntimeError):
    """Raised when a DVRIP command fails or returns a non-success Ret code."""

    def __init__(self, message: str, ret_code: int | None = None, raw: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.ret_code = ret_code
        self.raw = raw or {}


async def _read_dvrip_packet(reader: asyncio.StreamReader, timeout: float | None = 10.0) -> DVRIPPacket:
    """Read a complete DVRIP message, transparently reassembling multi-packet responses."""
    chunks: list[bytes] = []
    first_meta: tuple[int, int, int, int, int, int, int] | None = None

    while True:
        coro = reader.readexactly(DVRIP_HEADER_SIZE)
        header_bytes = await (asyncio.wait_for(coro, timeout=timeout) if timeout else coro)
        version, session_id, seq, total_pkts, cur_pkt, msg_id, data_len = decode_packet_header(header_bytes)
        if data_len > 16 * 1024 * 1024:
            raise DVRIPError(f"Unreasonable DVRIP payload length: {data_len}")
        body_coro = reader.readexactly(data_len)
        payload = await (asyncio.wait_for(body_coro, timeout=timeout) if timeout else body_coro)

        if first_meta is None:
            first_meta = (version, session_id, seq, total_pkts, cur_pkt, msg_id, data_len)
        chunks.append(payload)

        # Single packet (total_pkts == 0 or 1) or last packet in sequence
        if total_pkts <= 1 or cur_pkt + 1 >= total_pkts:
            break

    assert first_meta is not None
    version, session_id, seq, total_pkts, cur_pkt, msg_id, _ = first_meta
    return DVRIPPacket(
        msg_id=msg_id,
        payload=b"".join(chunks),
        session_id=session_id,
        sequence=seq,
        total_packets=total_pkts,
        current_packet=cur_pkt,
        version=version,
    )


class DVRIPClient:
    """Async client for Xiongmai / JFTech DVRs, NVRs, and IP cameras."""

    def __init__(
        self,
        host: str,
        port: int = 34567,
        username: str = "admin",
        password: str = "",
        timeout: float = 8.0,
        keepalive_interval: float = 20.0,
        debug_callback: DebugCallback | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        self.keepalive_interval = keepalive_interval
        self.debug_callback = debug_callback

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._cmd_lock = asyncio.Lock()
        self._dispatch_task: asyncio.Task[None] | None = None
        self._keepalive_task: asyncio.Task[None] | None = None
        self._pending: dict[int, asyncio.Future[DVRIPPacket]] = {}
        self._alarm_queues: list[asyncio.Queue[dict[str, Any]]] = []

        self.session_id: int = 0
        self.sequence: int = 0
        self.connected: bool = False
        self.channel_num: int = 1
        self.device_type: str = ""
        self.login_info: dict[str, Any] = {}

    def _emit_debug(self, direction: str, msg_id: int, detail: Any) -> None:
        if not self.debug_callback:
            return
        with suppress(Exception):
            self.debug_callback(
                {
                    "protocol": "dvrip",
                    "host": self.host,
                    "direction": direction,
                    "msg_id": msg_id,
                    "detail": detail,
                }
            )

    async def connect(self) -> dict[str, Any]:
        """Connect TCP control socket and authenticate via LOGIN_REQ (1000)."""
        await self.close()
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port),
            timeout=self.timeout,
        )
        self.session_id = 0
        self.sequence = 0

        # Attempt Sofia MD5 login first (standard across Xiongmai/XMeye devices)
        hashed = sofia_hash(self.password)
        login_payload = {
            "EncryptType": "MD5",
            "LoginType": "DVRIP-Web",
            "PassWord": hashed,
            "UserName": self.username,
        }
        rsp_pkt = await self._send_sync_direct(MsgID.LOGIN_REQ, login_payload)
        data = rsp_pkt.json()
        ret = data.get("Ret", 101)

        # Fallback: some firmware versions expect raw password for empty/plain auth
        if ret in (106, 203) and self.password == "":
            login_payload["PassWord"] = ""
            rsp_pkt = await self._send_sync_direct(MsgID.LOGIN_REQ, login_payload)
            data = rsp_pkt.json()
            ret = data.get("Ret", 101)

        if ret != 100:
            await self.close()
            reason = RET_CODES.get(ret, f"Error {ret}")
            raise DVRIPError(f"Login failed on {self.host}:{self.port} ({reason}, Ret={ret})", ret, data)

        self.session_id = parse_session_id(data.get("SessionID")) or rsp_pkt.session_id
        self.channel_num = int(data.get("ChannelNum", 1) or 1)
        self.device_type = str(data.get("DeviceType", ""))
        self.login_info = data
        self.connected = True

        self._dispatch_task = asyncio.create_task(self._reader_loop())
        if self.keepalive_interval > 0:
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())
        return data

    async def close(self) -> None:
        """Logout cleanly if connected and close TCP socket + background tasks."""
        was_connected = self.connected
        self.connected = False

        if self._keepalive_task:
            self._keepalive_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._keepalive_task
            self._keepalive_task = None

        if was_connected and self._writer and not self._writer.is_closing():
            with suppress(Exception):
                payload = {"Name": "", "SessionID": format_session_id(self.session_id)}
                raw = encode_packet(MsgID.LOGOUT_REQ, payload, self.session_id, self._next_seq())
                self._writer.write(raw)
                await asyncio.wait_for(self._writer.drain(), timeout=1.5)

        if self._dispatch_task:
            self._dispatch_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._dispatch_task
            self._dispatch_task = None

        if self._writer:
            with suppress(Exception):
                self._writer.close()
                await self._writer.wait_closed()
            self._writer = None
        self._reader = None

        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(DVRIPError("Connection closed"))
        self._pending.clear()

    def _next_seq(self) -> int:
        self.sequence = (self.sequence + 1) & 0xFFFFFFFF
        return self.sequence

    async def _send_sync_direct(self, msg_id: int, payload: dict[str, Any]) -> DVRIPPacket:
        """Used before the background reader loop starts (during login)."""
        assert self._writer is not None and self._reader is not None
        seq = self._next_seq()
        self._emit_debug("TX", msg_id, payload)
        self._writer.write(encode_packet(msg_id, payload, self.session_id, seq))
        await self._writer.drain()
        pkt = await _read_dvrip_packet(self._reader, timeout=self.timeout)
        with suppress(Exception):
            self._emit_debug("RX", pkt.msg_id, pkt.json())
        return pkt

    async def _reader_loop(self) -> None:
        """Demultiplex command responses and asynchronous alarm notifications on the control socket."""
        assert self._reader is not None
        try:
            while self.connected:
                pkt = await _read_dvrip_packet(self._reader, timeout=None)
                if pkt.msg_id == MsgID.ALARM_REQ:
                    try:
                        alarm_data = pkt.json()
                    except Exception:
                        alarm_data = {"raw": pkt.payload.hex()}
                    self._emit_debug("ALARM", pkt.msg_id, alarm_data)
                    for q in list(self._alarm_queues):
                        with suppress(asyncio.QueueFull):
                            q.put_nowait(alarm_data)
                    continue

                # Match pending future by response msg_id (usually req_id + 1) or oldest pending
                fut = self._pending.pop(pkt.msg_id, None)
                if fut is None and self._pending:
                    first_key = next(iter(self._pending))
                    fut = self._pending.pop(first_key)
                if fut and not fut.done():
                    fut.set_result(pkt)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("DVRIP reader loop ended for %s: %s", self.host, exc)
            self.connected = False
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(DVRIPError(f"Disconnected: {exc}"))
            self._pending.clear()

    async def _keepalive_loop(self) -> None:
        try:
            while self.connected:
                await asyncio.sleep(self.keepalive_interval)
                if not self.connected:
                    break
                try:
                    await self.request(
                        MsgID.KEEPALIVE_REQ,
                        {"Name": "KeepAlive", "SessionID": format_session_id(self.session_id)},
                    )
                except Exception as exc:
                    logger.warning("Keepalive failed on %s: %s", self.host, exc)
                    self.connected = False
                    break
        except asyncio.CancelledError:
            raise

    async def request(
        self,
        msg_id: int,
        payload: dict[str, Any],
        expected_rsp_id: int | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send a JSON DVRIP request and await its matched response."""
        if not self.connected or not self._writer:
            raise DVRIPError("Not connected to device")

        rsp_id = expected_rsp_id if expected_rsp_id is not None else msg_id + 1
        body = dict(payload)
        body.setdefault("SessionID", format_session_id(self.session_id))

        async with self._cmd_lock:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[DVRIPPacket] = loop.create_future()
            self._pending[rsp_id] = fut
            try:
                seq = self._next_seq()
                self._emit_debug("TX", msg_id, body)
                self._writer.write(encode_packet(msg_id, body, self.session_id, seq))
                await self._writer.drain()
                pkt = await asyncio.wait_for(fut, timeout=timeout or self.timeout)
                data = pkt.json()
                self._emit_debug("RX", pkt.msg_id, data)
                return data
            except asyncio.TimeoutError:
                self._pending.pop(rsp_id, None)
                raise DVRIPError(f"Timeout waiting for response to msg_id={msg_id}")
            except Exception:
                self._pending.pop(rsp_id, None)
                raise

    # ------------------------------------------------------------------
    # System Info, Abilities & Configuration
    # ------------------------------------------------------------------
    async def get_system_info(self, name: str = "SystemInfo") -> dict[str, Any]:
        return await self.request(MsgID.SYSINFO_REQ, {"Name": name})

    async def get_ability(self, name: str = "SystemFunction") -> dict[str, Any]:
        return await self.request(MsgID.ABILITY_GET, {"Name": name})

    async def get_config(self, name: str) -> dict[str, Any]:
        return await self.request(MsgID.CONFIG_GET, {"Name": name})

    async def set_config(self, name: str, value: Any) -> dict[str, Any]:
        return await self.request(MsgID.CONFIG_SET, {"Name": name, name: value})

    async def get_users(self) -> dict[str, Any]:
        return await self.request(MsgID.USERS_GET, {"Name": "Users"})

    async def get_groups(self) -> dict[str, Any]:
        return await self.request(MsgID.GROUPS_GET, {"Name": "Groups"})

    async def get_time(self) -> dict[str, Any]:
        return await self.request(MsgID.TIMEQUERY_REQ, {"Name": "OPTimeQuery"})

    async def reboot(self) -> dict[str, Any]:
        return await self.request(
            MsgID.SYSMANAGER_REQ,
            {"Name": "OPMachine", "OPMachine": {"Action": "Reboot"}},
        )

    # ------------------------------------------------------------------
    # PTZ Control
    # ------------------------------------------------------------------
    async def ptz_control(
        self,
        channel: int,
        command: str,
        step: int = 4,
        preset: int = -1,
        stop: bool = False,
    ) -> dict[str, Any]:
        dvrip_cmd = PTZ_COMMANDS.get(command.lower(), command)
        is_preset_cmd = dvrip_cmd in ("SetPreset", "GotoPreset", "ClearPreset")
        # Verified from extracted Web/plugin/class.js:497 & XNetSDK.dll:
        # Directional/zoom/focus commands use Preset=65535 to START and Preset=-1 to STOP,
        # with AUX.Status="On".
        if is_preset_cmd:
            effective_preset = preset if preset >= 0 else 1
        else:
            effective_preset = -1 if stop else 65535

        param: dict[str, Any] = {
            "AUX": {"Number": 0, "Status": "On"},
            "Channel": channel,
            "MenuOpts": "Enter",
            "POINT": {"bottom": 0, "left": 0, "right": 0, "top": 0},
            "Pattern": "SetBegin",
            "Preset": effective_preset,
            "Step": step,
            "Tour": 0,
        }
        payload = {
            "Name": "OPPTZControl",
            "OPPTZControl": {
                "Command": dvrip_cmd,
                "Parameter": param,
            },
        }
        return await self.request(MsgID.PTZ_REQ, payload)

    # ------------------------------------------------------------------
    # Alarms (Real-time push over control socket)
    # ------------------------------------------------------------------
    async def enable_alarms(self) -> dict[str, Any]:
        return await self.request(MsgID.GUARD_REQ, {"Name": ""})

    async def disable_alarms(self) -> dict[str, Any]:
        return await self.request(MsgID.UNGUARD_REQ, {"Name": ""})

    async def iter_alarms(self) -> AsyncIterator[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._alarm_queues.append(q)
        try:
            with suppress(Exception):
                await self.enable_alarms()
            while self.connected:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=1.0)
                    yield item
                except asyncio.TimeoutError:
                    continue
        finally:
            if q in self._alarm_queues:
                self._alarm_queues.remove(q)

    # ------------------------------------------------------------------
    # Playback Search (Calendar & Files)
    # ------------------------------------------------------------------
    async def search_calendar(self, year: int, month: int, channel: int = 0) -> dict[str, Any]:
        payload = {
            "Name": "OPFileQuery",
            "OPFileQuery": {
                "BeginTime": f"{year:04d}-{month:02d}-01 00:00:00",
                "EndTime": f"{year:04d}-{month:02d}-31 23:59:59",
                "Channel": channel,
                "DriverTypeMask": "0x0000FFFF",
                "Event": "*",
                "StreamType": "0x00000000",
                "Type": "h264",
            },
        }
        return await self.request(MsgID.FILESEARCH_REQ, payload)

    async def search_files(
        self,
        channel: int,
        start_time: str,
        end_time: str,
        event: str = "*",
        file_type: str = "h264",
    ) -> list[dict[str, Any]]:
        """Query recorded files on the DVR/camera between start_time and end_time."""
        payload = {
            "Name": "OPFileQuery",
            "OPFileQuery": {
                "BeginTime": start_time,
                "EndTime": end_time,
                "Channel": channel,
                "DriverTypeMask": "0x0000FFFF",
                "Event": event,
                "StreamType": "0x00000000",
                "Type": file_type,
            },
        }
        rsp = await self.request(MsgID.FILESEARCH_REQ, payload)
        files = rsp.get("OPFileQuery")
        if isinstance(files, list):
            return files
        return []

    # ------------------------------------------------------------------
    # Live Video Streaming (Secondary TCP Media Connection)
    # ------------------------------------------------------------------
    async def stream_live(
        self,
        channel: int = 0,
        stream_type: str = "Main",
    ) -> AsyncIterator[MediaFrame]:
        """Open a dedicated media TCP socket, claim live stream, and yield demuxed frames."""
        if not self.connected:
            raise DVRIPError("Not connected to device")

        stype = "Main" if str(stream_type).lower() in ("0", "main") else "Extra1"
        media_reader, media_writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port),
            timeout=self.timeout,
        )
        demuxer = MediaDemuxer()

        claim_payload = {
            "Name": "OPMonitor",
            "OPMonitor": {
                "Action": "Claim",
                "Parameter": {
                    "Channel": channel,
                    "CombinMode": "NONE",
                    "StreamType": stype,
                    "TransMode": "TCP",
                },
            },
            "SessionID": format_session_id(self.session_id),
        }

        try:
            # 1. Claim on media socket
            media_writer.write(encode_packet(MsgID.MONITOR_CLAIM, claim_payload, self.session_id, 0))
            await media_writer.drain()
            claim_rsp = await _read_dvrip_packet(media_reader, timeout=self.timeout)
            claim_json = claim_rsp.json()
            if claim_json.get("Ret", 100) != 100:
                raise DVRIPError(f"MONITOR_CLAIM rejected: {claim_json}", claim_json.get("Ret"), claim_json)

            # 2. Start on control socket
            start_payload = {
                "Name": "OPMonitor",
                "OPMonitor": {
                    "Action": "Start",
                    "Parameter": {
                        "Channel": channel,
                        "CombinMode": "NONE",
                        "StreamType": stype,
                        "TransMode": "TCP",
                    },
                },
            }
            start_rsp = await self.request(MsgID.MONITOR_REQ, start_payload)
            if start_rsp.get("Ret", 100) != 100:
                raise DVRIPError(f"OPMonitor Start rejected: {start_rsp}", start_rsp.get("Ret"), start_rsp)

            # 3. Read continuous MONITOR_DATA packets on media socket
            while self.connected:
                pkt = await _read_dvrip_packet(media_reader, timeout=15.0)
                if pkt.msg_id == MsgID.MONITOR_DATA:
                    for frame in demuxer.feed(pkt.payload):
                        yield frame
        finally:
            with suppress(Exception):
                if self.connected:
                    await self.request(
                        MsgID.MONITOR_REQ,
                        {
                            "Name": "OPMonitor",
                            "OPMonitor": {
                                "Action": "Stop",
                                "Parameter": {
                                    "Channel": channel,
                                    "CombinMode": "NONE",
                                    "StreamType": stype,
                                    "TransMode": "TCP",
                                },
                            },
                        },
                        timeout=2.0,
                    )
            with suppress(Exception):
                media_writer.close()
                await media_writer.wait_closed()

    # ------------------------------------------------------------------
    # Recorded Playback & Clip Download (Secondary TCP Media Connection)
    # ------------------------------------------------------------------
    async def stream_playback(
        self,
        channel: int,
        start_time: str,
        end_time: str,
        filename: str = "",
        download: bool = False,
        control_queue: asyncio.Queue[dict[str, Any]] | None = None,
    ) -> AsyncIterator[MediaFrame]:
        """Stream recorded video by filename or time range, with optional pause/seek/speed control."""
        if not self.connected:
            raise DVRIPError("Not connected to device")

        media_reader, media_writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port),
            timeout=self.timeout,
        )
        demuxer = MediaDemuxer()

        action = "DownloadStart" if download else "Start"
        claim_action = "Claim"
        pb_param: dict[str, Any] = {
            "FileName": filename,
            "TransMode": "TCP",
        }
        if not filename:
            pb_param["Channel"] = channel
            pb_param["StreamType"] = "Main"

        claim_payload = {
            "Name": "OPPlayBack",
            "OPPlayBack": {
                "Action": claim_action,
                "StartTime": start_time,
                "EndTime": end_time,
                "Parameter": pb_param,
            },
            "SessionID": format_session_id(self.session_id),
        }

        async def _control_worker() -> None:
            if not control_queue:
                return
            while True:
                cmd = await control_queue.get()
                pb_action = cmd.get("action", "Pause")
                pb_req = {
                    "Name": "OPPlayBack",
                    "OPPlayBack": {
                        "Action": pb_action,
                        "StartTime": cmd.get("start_time", start_time),
                        "EndTime": cmd.get("end_time", end_time),
                        "Parameter": {**pb_param, **cmd.get("parameter", {})},
                    },
                }
                with suppress(Exception):
                    await self.request(MsgID.PLAY_REQ, pb_req, timeout=3.0)

        ctrl_task = asyncio.create_task(_control_worker()) if control_queue else None

        try:
            media_writer.write(encode_packet(MsgID.PLAY_CLAIM, claim_payload, self.session_id, 0))
            await media_writer.drain()
            claim_rsp = await _read_dvrip_packet(media_reader, timeout=self.timeout)
            claim_json = claim_rsp.json()
            if claim_json.get("Ret", 100) != 100:
                raise DVRIPError(f"PLAY_CLAIM rejected: {claim_json}", claim_json.get("Ret"), claim_json)

            start_payload = {
                "Name": "OPPlayBack",
                "OPPlayBack": {
                    "Action": action,
                    "StartTime": start_time,
                    "EndTime": end_time,
                    "Parameter": pb_param,
                },
            }
            start_rsp = await self.request(MsgID.PLAY_REQ, start_payload)
            if start_rsp.get("Ret", 100) != 100:
                raise DVRIPError(f"OPPlayBack {action} rejected: {start_rsp}", start_rsp.get("Ret"), start_rsp)

            while self.connected:
                try:
                    pkt = await _read_dvrip_packet(media_reader, timeout=15.0)
                except asyncio.IncompleteReadError:
                    break
                if pkt.msg_id == MsgID.PLAY_EOF:
                    break
                if pkt.msg_id in (MsgID.PLAY_DATA, MsgID.MONITOR_DATA):
                    for frame in demuxer.feed(pkt.payload):
                        yield frame
        finally:
            if ctrl_task:
                ctrl_task.cancel()
                with suppress(asyncio.CancelledError):
                    await ctrl_task
            with suppress(Exception):
                if self.connected:
                    await self.request(
                        MsgID.PLAY_REQ,
                        {
                            "Name": "OPPlayBack",
                            "OPPlayBack": {
                                "Action": "DownloadStop" if download else "Stop",
                                "StartTime": start_time,
                                "EndTime": end_time,
                                "Parameter": pb_param,
                            },
                        },
                        timeout=2.0,
                    )
            with suppress(Exception):
                media_writer.close()
                await media_writer.wait_closed()

    # ------------------------------------------------------------------
    # Two-Way Audio / Talk (OPTalk G.711A 8kHz)
    # ------------------------------------------------------------------
    async def open_talk_session(self, channel: int = 0) -> "TalkSession":
        if not self.connected:
            raise DVRIPError("Not connected to device")

        talk_reader, talk_writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port),
            timeout=self.timeout,
        )
        claim_payload = {
            "Name": "OPTalk",
            "OPTalk": {
                "Action": "Claim",
                "Channel": channel,
                "AudioFormat": {
                    "BitRate": 64,
                    "EncodeType": "G711_ALAW",
                    "SampleBit": 8,
                    "SampleRate": 8000,
                },
            },
            "SessionID": format_session_id(self.session_id),
        }
        try:
            talk_writer.write(encode_packet(MsgID.TALK_CLAIM, claim_payload, self.session_id, 0))
            await talk_writer.drain()
            claim_rsp = await _read_dvrip_packet(talk_reader, timeout=self.timeout)
            if claim_rsp.json().get("Ret", 100) != 100:
                raise DVRIPError(f"TALK_CLAIM rejected: {claim_rsp.json()}")

            start_rsp = await self.request(
                MsgID.TALK_REQ,
                {
                    "Name": "OPTalk",
                    "OPTalk": {
                        "Action": "Start",
                        "Channel": channel,
                        "AudioFormat": {
                            "BitRate": 64,
                            "EncodeType": "G711_ALAW",
                            "SampleBit": 8,
                            "SampleRate": 8000,
                        },
                    },
                },
            )
            if start_rsp.get("Ret", 100) != 100:
                raise DVRIPError(f"OPTalk Start rejected: {start_rsp}")
            return TalkSession(self, talk_reader, talk_writer)
        except Exception:
            with suppress(Exception):
                talk_writer.close()
                await talk_writer.wait_closed()
            raise


class TalkSession:
    """Active two-way audio session over a dedicated DVRIP talk TCP socket."""

    def __init__(
        self,
        client: DVRIPClient,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._client = client
        self._reader = reader
        self._writer = writer
        self._seq = 0
        self.closed = False

    async def send_g711a(self, g711a_bytes: bytes) -> None:
        if self.closed or not g711a_bytes:
            return
        self._seq += 1
        wrapped = wrap_g711a_talk_frame(g711a_bytes)
        pkt = encode_packet(MsgID.TALK_CU_PU_DATA, wrapped, self._client.session_id, self._seq)
        self._writer.write(pkt)
        await self._writer.drain()

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with suppress(Exception):
            if self._client.connected:
                await self._client.request(
                    MsgID.TALK_REQ,
                    {"Name": "OPTalk", "OPTalk": {"Action": "Stop"}},
                    timeout=2.0,
                )
        with suppress(Exception):
            self._writer.close()
            await self._writer.wait_closed()
