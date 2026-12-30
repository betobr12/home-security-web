"""Central application state: active DVRIP connections, frame cache, recordings, and debug bus."""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import suppress
from datetime import datetime
from typing import Any

from backend.config_store import AppSettings, DeviceProfile
from backend.db import build_stores
from backend.dvrip.client import DVRIPClient
from backend.media.broadcaster import LiveStreamHub
from backend.media.recorder import RecordingManager


class AppState:
    """Holds live runtime state shared across REST APIs, WebSockets, and the local bridge."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or AppSettings.load()
        self.settings.ensure_dirs()
        self.device_store, self.auth_store = build_stores(self.settings)
        self.recordings = RecordingManager(
            recordings_dir=self.settings.recordings_dir,
            ffmpeg_path=self.settings.ffmpeg_path,
        )
        self.stream_hub = LiveStreamHub(
            ffmpeg_path=self.settings.ffmpeg_path,
            transcode_hevc=self.settings.transcode_hevc_to_h264,
        )
        self.clients: dict[str, DVRIPClient] = {}
        self._client_locks: dict[str, asyncio.Lock] = {}
        # Latest I-frame cache: (device_id, channel) -> (codec, raw_annexb_bytes)
        self.keyframe_cache: dict[tuple[str, int], tuple[str, bytes]] = {}
        # Live audio subscribers: (device_id, channel) -> list of queues receiving raw G.711A bytes
        self.audio_queues: dict[tuple[str, int], list[asyncio.Queue[bytes]]] = {}
        # Debug protocol inspector ring buffer + live WS queues
        self.debug_history: deque[dict[str, Any]] = deque(maxlen=300)
        self._debug_queues: list[asyncio.Queue[dict[str, Any]]] = []
        self.bridge_active_port: int = self.settings.bridge_port

    def publish_audio(self, device_id: str, channel: int, g711a_bytes: bytes) -> None:
        queues = self.audio_queues.get((device_id, channel))
        if not queues:
            return
        for q in list(queues):
            if q.full():
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with suppress(asyncio.QueueFull):
                q.put_nowait(g711a_bytes)

    def subscribe_audio(self, device_id: str, channel: int) -> asyncio.Queue[bytes]:
        q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)
        self.audio_queues.setdefault((device_id, channel), []).append(q)
        return q

    def unsubscribe_audio(self, device_id: str, channel: int, q: asyncio.Queue[bytes]) -> None:
        key = (device_id, channel)
        queues = self.audio_queues.get(key)
        if queues and q in queues:
            queues.remove(q)
            if not queues:
                self.audio_queues.pop(key, None)

    def emit_debug(self, event: dict[str, Any]) -> None:
        if not self.settings.print_log:
            return
        enriched = {"ts": datetime.now().strftime("%H:%M:%S.%f")[:-3], **event}
        self.debug_history.append(enriched)
        for q in list(self._debug_queues):
            with suppress(asyncio.QueueFull):
                q.put_nowait(enriched)

    def subscribe_debug(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._debug_queues.append(q)
        return q

    def unsubscribe_debug(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        if q in self._debug_queues:
            self._debug_queues.remove(q)

    def _lock_for(self, device_id: str) -> asyncio.Lock:
        lock = self._client_locks.get(device_id)
        if lock is None:
            lock = asyncio.Lock()
            self._client_locks[device_id] = lock
        return lock

    async def get_client(self, device_id: str, auto_connect: bool = True) -> DVRIPClient:
        profile = self.device_store.get(device_id)
        if not profile:
            raise KeyError(f"Unknown device_id: {device_id}")

        async with self._lock_for(device_id):
            client = self.clients.get(device_id)
            if client and client.connected:
                return client
            if not auto_connect:
                raise ConnectionError(f"Device {device_id} is not connected")
            return await self._connect_profile(profile)

    async def connect_device(self, device_id: str, force: bool = False) -> dict[str, Any]:
        profile = self.device_store.get(device_id)
        if not profile:
            raise KeyError(f"Unknown device_id: {device_id}")
        async with self._lock_for(device_id):
            existing = self.clients.get(device_id)
            if existing and existing.connected and not force:
                client = existing
            else:
                client = await self._connect_profile(profile)
            return {
                "connected": True,
                "device_id": device_id,
                "channels": client.channel_num,
                "device_type": client.device_type,
                "login_info": client.login_info,
            }

    async def _connect_profile(self, profile: DeviceProfile) -> DVRIPClient:
        old = self.clients.pop(profile.id, None)
        if old:
            await old.close()
        client = DVRIPClient(
            host=profile.host,
            port=profile.port,
            username=profile.username,
            password=profile.password,
            timeout=self.settings.dvrip_connect_timeout,
            keepalive_interval=self.settings.dvrip_keepalive_interval,
            debug_callback=self.emit_debug,
        )
        await client.connect()
        self.clients[profile.id] = client
        if client.channel_num != profile.channels:
            self.device_store.update(profile.id, channels=client.channel_num)
        return client

    async def disconnect_device(self, device_id: str) -> None:
        await self.stream_hub.stop_device(device_id)
        async with self._lock_for(device_id):
            client = self.clients.pop(device_id, None)
            if client:
                await client.close()

    async def shutdown(self) -> None:
        await self.stream_hub.stop_all()
        await self.recordings.stop_all()
        for dev_id in list(self.clients.keys()):
            await self.disconnect_device(dev_id)
