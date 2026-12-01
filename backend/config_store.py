"""Open configuration loader and persistent device profile store."""

from __future__ import annotations

import configparser
import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.ini"


@dataclass
class AppSettings:
    host: str = "127.0.0.1"
    port: int = 8090
    bridge_enabled: bool = True
    bridge_host: str = "127.0.0.1"
    bridge_port: int = 54455
    ffmpeg_path: str = ""
    default_stream_mode: str = "fmp4"
    transcode_hevc_to_h264: bool = True
    recordings_dir: Path = field(default_factory=lambda: Path("~/Videos/VideoPlayTool").expanduser())
    snapshots_dir: Path = field(default_factory=lambda: Path("~/Pictures/VideoPlayTool").expanduser())
    config_dir: Path = field(default_factory=lambda: Path("~/.config/videoplaytool-linux").expanduser())
    dvrip_default_port: int = 34567
    dvrip_discovery_port: int = 34569
    dvrip_connect_timeout: float = 8.0
    dvrip_keepalive_interval: float = 20.0
    print_log: bool = True
    auto_preview_num: int = 8

    @classmethod
    def load(cls, path: Path | None = None) -> "AppSettings":
        cfg_path = path or DEFAULT_SETTINGS_PATH
        settings = cls()
        if not cfg_path.exists():
            return settings

        parser = configparser.ConfigParser()
        parser.read(cfg_path, encoding="utf-8")

        if parser.has_section("server"):
            settings.host = parser.get("server", "host", fallback=settings.host).strip()
            settings.port = parser.getint("server", "port", fallback=settings.port)
            settings.bridge_enabled = parser.getboolean(
                "server", "bridge_enabled", fallback=settings.bridge_enabled
            )
            settings.bridge_host = parser.get("server", "bridge_host", fallback=settings.bridge_host).strip()
            settings.bridge_port = parser.getint("server", "bridge_port", fallback=settings.bridge_port)

        if parser.has_section("media"):
            settings.ffmpeg_path = parser.get("media", "ffmpeg_path", fallback="").strip()
            settings.default_stream_mode = parser.get(
                "media", "default_stream_mode", fallback=settings.default_stream_mode
            ).strip()
            settings.transcode_hevc_to_h264 = parser.getboolean(
                "media", "transcode_hevc_to_h264", fallback=settings.transcode_hevc_to_h264
            )

        if parser.has_section("paths"):
            rec = parser.get("paths", "recordings_dir", fallback=str(settings.recordings_dir)).strip()
            snap = parser.get("paths", "snapshots_dir", fallback=str(settings.snapshots_dir)).strip()
            cfg = parser.get("paths", "config_dir", fallback=str(settings.config_dir)).strip()
            settings.recordings_dir = Path(rec).expanduser()
            settings.snapshots_dir = Path(snap).expanduser()
            settings.config_dir = Path(cfg).expanduser()

        if parser.has_section("dvrip"):
            settings.dvrip_default_port = parser.getint(
                "dvrip", "default_port", fallback=settings.dvrip_default_port
            )
            settings.dvrip_discovery_port = parser.getint(
                "dvrip", "discovery_port", fallback=settings.dvrip_discovery_port
            )
            settings.dvrip_connect_timeout = parser.getfloat(
                "dvrip", "connect_timeout", fallback=settings.dvrip_connect_timeout
            )
            settings.dvrip_keepalive_interval = parser.getfloat(
                "dvrip", "keepalive_interval", fallback=settings.dvrip_keepalive_interval
            )

        if parser.has_section("debug"):
            settings.print_log = parser.getboolean("debug", "print_log", fallback=settings.print_log)
            settings.auto_preview_num = parser.getint(
                "debug", "auto_preview_num", fallback=settings.auto_preview_num
            )

        return settings

    def ensure_dirs(self) -> None:
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.config_dir.mkdir(parents=True, exist_ok=True)


@dataclass
class DeviceProfile:
    id: str
    name: str
    host: str
    port: int = 34567
    http_port: int = 80
    username: str = "admin"
    password: str = ""
    channels: int = 1
    mac: str = ""
    serial: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["has_password"] = bool(self.password)
        data.pop("password", None)
        return data


class DeviceStore:
    """JSON-backed persistence for saved camera/DVR profiles."""

    def __init__(self, store_file: Path) -> None:
        self.store_file = store_file
        self.store_file.parent.mkdir(parents=True, exist_ok=True)
        self._devices: dict[str, DeviceProfile] = {}
        self._load()

    def _load(self) -> None:
        if not self.store_file.exists():
            return
        try:
            raw = json.loads(self.store_file.read_text(encoding="utf-8"))
            for item in raw:
                dev = DeviceProfile(**item)
                self._devices[dev.id] = dev
        except Exception:
            self._devices = {}

    def _save(self) -> None:
        payload = [asdict(d) for d in self._devices.values()]
        self.store_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def list_devices(self) -> list[DeviceProfile]:
        return list(self._devices.values())

    def get(self, device_id: str) -> DeviceProfile | None:
        return self._devices.get(device_id)

    def add(
        self,
        name: str,
        host: str,
        port: int = 34567,
        http_port: int = 80,
        username: str = "admin",
        password: str = "",
        channels: int = 1,
        mac: str = "",
        serial: str = "",
        device_id: str | None = None,
    ) -> DeviceProfile:
        dev = DeviceProfile(
            id=device_id or uuid.uuid4().hex[:12],
            name=name.strip() or host,
            host=host.strip(),
            port=port,
            http_port=http_port,
            username=username,
            password=password,
            channels=max(1, channels),
            mac=mac,
            serial=serial,
        )
        self._devices[dev.id] = dev
        self._save()
        return dev

    def update(self, device_id: str, **updates: Any) -> DeviceProfile | None:
        dev = self._devices.get(device_id)
        if not dev:
            return None
        for key, value in updates.items():
            if value is not None and hasattr(dev, key):
                setattr(dev, key, value)
        self._save()
        return dev

    def delete(self, device_id: str) -> bool:
        if device_id in self._devices:
            del self._devices[device_id]
            self._save()
            return True
        return False
