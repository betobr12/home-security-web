"""End-to-end FastAPI REST & WebSocket tests (Devices, Config, PTZ, Playback, Snapshot/FFmpeg)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config_store import AppSettings
from backend.dvrip.mock_server import MockDVRIPServer
from backend.main import create_app


@pytest.mark.asyncio
async def test_full_rest_and_streaming_pipeline(tmp_path: Path) -> None:
    server = MockDVRIPServer(username="admin", password="123", channels=2)
    port = await server.start()

    settings = AppSettings(
        recordings_dir=tmp_path / "rec",
        snapshots_dir=tmp_path / "snap",
        config_dir=tmp_path / "cfg",
    )
    app = create_app(settings=settings)
    out: dict = {}

    def _run_client() -> None:
        with TestClient(app) as tc:
            # 1. Health & Frontend root
            h = tc.get("/api/health")
            assert h.status_code == 200
            out["health"] = h.json()
            assert tc.get("/").status_code == 200

            # 2. Add & connect device
            dev = tc.post(
                "/api/devices",
                json={"name": "Lab Cam", "host": "127.0.0.1", "port": port, "username": "admin", "password": "123"},
            ).json()
            dev_id = dev["id"]
            conn = tc.post(f"/api/devices/{dev_id}/connect")
            assert conn.status_code == 200
            assert conn.json()["channels"] == 2

            # 3. Config overview + section GET/PUT
            sys_ov = tc.get(f"/api/config/{dev_id}/system")
            assert sys_ov.status_code == 200
            assert sys_ov.json()["system_info"]["DeviceModel"] == "MockXM-4CH"

            sec = tc.get(f"/api/config/{dev_id}/section/General.General").json()
            assert sec["ret"] == 100
            sec["value"]["MachineName"] = "UpdatedViaAPI"
            put_rsp = tc.put(f"/api/config/{dev_id}/section/General.General", json={"value": sec["value"]}).json()
            assert put_rsp["ok"] is True

            # 4. PTZ API
            ptz = tc.post(f"/api/ptz/{dev_id}/0", json={"command": "zoom_in", "step": 3})
            assert ptz.status_code == 200
            assert ptz.json()["ok"] is True

            # 5. Playback search API
            pb = tc.get(
                f"/api/playback/{dev_id}/files",
                params={"channel": 0, "start_time": "2026-12-01 00:00:00", "end_time": "2026-12-01 23:59:59"},
            )
            assert pb.status_code == 200
            assert pb.json()["count"] == 2

            # 6. Snapshot via FFmpeg pipeline
            snap = tc.post(f"/api/live/{dev_id}/0/snapshot?save=true")
            assert snap.status_code == 200
            assert snap.headers["content-type"] == "image/jpeg"
            assert snap.content[:2] == b"\xff\xd8"
            out["snapshot_size"] = len(snap.content)

            # 7. Clip download remuxed to MP4 via FFmpeg
            dl = tc.post(
                f"/api/playback/{dev_id}/download",
                params={
                    "channel": 0,
                    "start_time": "2026-12-01 08:00:00",
                    "end_time": "2026-12-01 08:30:00",
                    "filename": pb.json()["files"][0]["FileName"],
                },
            )
            assert dl.status_code == 200
            assert dl.headers["content-type"] == "video/mp4"
            assert b"ftyp" in dl.content[:64]
            out["mp4_size"] = len(dl.content)

            # 8. Delete device
            assert tc.delete(f"/api/devices/{dev_id}").status_code == 200

    t = threading.Thread(target=_run_client)
    t.start()
    while t.is_alive():
        await asyncio.sleep(0.02)
    t.join()

    await server.stop()
    assert out["health"]["ffmpeg"] != "missing"
    assert out["snapshot_size"] > 100
    assert out["mp4_size"] > 100


@pytest.mark.asyncio
async def test_concurrent_live_viewers_share_stream(tmp_path: Path) -> None:
    """Two devices/browsers watching the same camera channel share one upstream stream without dropping."""
    server = MockDVRIPServer(username="admin", password="123", channels=1)
    port = await server.start()
    settings = AppSettings(
        recordings_dir=tmp_path / "rec",
        snapshots_dir=tmp_path / "snap",
        config_dir=tmp_path / "cfg",
    )
    app = create_app(settings=settings)
    got: dict = {"ws1": 0, "ws2": 0}

    def _run_two_clients() -> None:
        with TestClient(app) as tc:
            dev = tc.post(
                "/api/devices",
                json={"name": "Shared Cam", "host": "127.0.0.1", "port": port, "username": "admin", "password": "123"},
            ).json()
            dev_id = dev["id"]
            with tc.websocket_connect(f"/ws/live/{dev_id}/0?stream=Main&mode=fmp4") as ws1:
                meta1 = ws1.receive_json()
                assert meta1["type"] == "meta"
                c1 = ws1.receive_bytes()
                assert len(c1) > 0
                got["ws1"] += len(c1)

                # Second device joins the exact same camera channel while ws1 is still open
                with tc.websocket_connect(f"/ws/live/{dev_id}/0?stream=Main&mode=fmp4") as ws2:
                    meta2 = ws2.receive_json()
                    assert meta2["type"] == "meta"
                    c2 = ws2.receive_bytes()
                    assert len(c2) > 0
                    got["ws2"] += len(c2)

                    # ws1 continues receiving live bytes without losing connection
                    c1_next = ws1.receive_bytes()
                    assert len(c1_next) > 0
                    got["ws1"] += len(c1_next)

    t = threading.Thread(target=_run_two_clients)
    t.start()
    while t.is_alive():
        await asyncio.sleep(0.02)
    t.join()

    await server.stop()
    assert got["ws1"] > 0
    assert got["ws2"] > 0
