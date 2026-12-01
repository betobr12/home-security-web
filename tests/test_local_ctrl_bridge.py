"""Tests for the drop-in VideoPlayTool.exe /Cmd-WebLocalCtrl & /VideoPlay bridge."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config_store import AppSettings
from backend.dvrip.mock_server import MockDVRIPServer
from backend.main import create_app


def _make_test_app(tmp_path: Path):
    settings = AppSettings(
        recordings_dir=tmp_path / "rec",
        snapshots_dir=tmp_path / "snap",
        config_dir=tmp_path / "cfg",
        bridge_port=54455,
    )
    return create_app(settings=settings)


def test_cmd_web_local_ctrl_maintype_1_33_99(tmp_path: Path) -> None:
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        r1 = client.post("/Cmd-WebLocalCtrl", json={"MainType": 1, "SubType": 0, "WebStyle": "general"})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["MainRsp"] == 1
        assert d1["ExeVersion"] == "4.0.9.1"
        assert d1["Version"] == "V5.1.3.8"
        assert d1["Ret"] == 100

        r33 = client.post("/Cmd-WebLocalCtrl", json={"MainType": 33, "SubType": 0})
        assert r33.status_code == 200
        assert r33.json()["MainRsp"] == 33
        assert r33.json()["Ret"] == 100

        r99 = client.post("/Cmd-WebLocalCtrl", json={"MainType": 99, "SubType": 0})
        assert r99.status_code == 200
        d99 = r99.json()
        assert d99["MainRsp"] == 99
        assert d99["Ret"] == 100
        assert isinstance(d99["port"], int)


@pytest.mark.asyncio
async def test_videoplay_websocket_login_ptz_and_config(tmp_path: Path) -> None:
    server = MockDVRIPServer(username="admin", password="pw", channels=4)
    port = await server.start()
    app = _make_test_app(tmp_path)

    try:
        # Use httpx/starlette TestClient in thread-safe manner via sync WS inside TestClient?
        # Since MockDVRIPServer runs on the current event loop, use websockets or async ASGI?
        # Even simpler: run TestClient in a separate thread or test the WS protocol with MockDVRIPServer on its own loop.
        import threading

        results = {}

        def _run_ws():
            with TestClient(app) as tc:
                with tc.websocket_connect("/VideoPlay") as ws:
                    ws.send_json({"MainType": 18, "SubType": 51})
                    results["cfg"] = ws.receive_json()

                    ws.send_json({"MainType": 37, "SubType": 0})
                    results["ver"] = ws.receive_json()

                    ws.send_json(
                        {"MainType": 8, "SubType": 0, "IP": "127.0.0.1", "Port": port, "UserName": "admin", "PassWord": "pw"}
                    )
                    results["login"] = ws.receive_json()

                    ws.send_json({"MainType": 24, "SubType": 0, "Channel": 0, "Step": 4})
                    results["ptz"] = ws.receive_json()

                    ws.send_json({"MainType": 9, "SubType": 0})
                    results["logout"] = ws.receive_json()

        t = threading.Thread(target=_run_ws)
        t.start()
        while t.is_alive():
            await __import__("asyncio").sleep(0.02)
        t.join()

        assert results["cfg"]["Ret"] == 100
        assert "RecPath" in results["cfg"]
        assert results["ver"]["ExeVersion"] == "4.0.9.1"
        assert results["login"]["Ret"] == 100
        assert results["login"]["ChannelNum"] == 4
        assert results["ptz"]["Ret"] == 100
        assert results["logout"]["Ret"] == 100
    finally:
        await server.stop()
