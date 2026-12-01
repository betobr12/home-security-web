"""Integration tests for async DVRIPClient against the in-process MockDVRIPServer."""

from __future__ import annotations

import asyncio

import pytest

from backend.dvrip.client import DVRIPClient, DVRIPError
from backend.dvrip.mock_server import MockDVRIPServer


@pytest.mark.asyncio
async def test_client_login_config_ptz_playback_talk_and_alarms() -> None:
    server = MockDVRIPServer(username="admin", password="secret", channels=4)
    port = await server.start()
    client = DVRIPClient("127.0.0.1", port=port, username="admin", password="secret", keepalive_interval=0)

    try:
        info = await client.connect()
        assert info["Ret"] == 100
        assert client.connected
        assert client.channel_num == 4

        # System info & Users
        sys_info = await client.get_system_info("SystemInfo")
        assert sys_info["SystemInfo"]["DeviceModel"] == "MockXM-4CH"
        users = await client.get_users()
        assert len(users["Users"]) == 2

        # Config GET & SET
        gen = await client.get_config("General.General")
        assert gen["General.General"]["MachineName"] == "MockXM-DVR"
        updated = dict(gen["General.General"], MachineName="PopOS-Camera-01")
        set_rsp = await client.set_config("General.General", updated)
        assert set_rsp["Ret"] == 100
        gen2 = await client.get_config("General.General")
        assert gen2["General.General"]["MachineName"] == "PopOS-Camera-01"

        # PTZ control
        ptz_rsp = await client.ptz_control(channel=0, command="up", step=5)
        assert ptz_rsp["Ret"] == 100
        assert server.ptz_log[-1]["Command"] == "DirectionUp"

        # File search
        files = await client.search_files(0, "2026-12-01 00:00:00", "2026-12-01 23:59:59")
        assert len(files) == 2

        # Live video stream frames
        live_frames = []
        async for frame in client.stream_live(channel=0, stream_type="Main"):
            live_frames.append(frame)
            if len(live_frames) >= 3:
                break
        assert live_frames[0].kind == "video_i"
        assert len(live_frames) == 3

        # Playback video stream frames (finishes on PLAY_EOF)
        pb_frames = []
        async for frame in client.stream_playback(
            channel=0,
            start_time="2026-12-01 08:00:00",
            end_time="2026-12-01 08:30:00",
            filename=files[0]["FileName"],
        ):
            pb_frames.append(frame)
        assert len(pb_frames) >= 4

        # Two-way talk session
        talk = await client.open_talk_session()
        await talk.send_g711a(b"\xd5" * 320)
        await asyncio.sleep(0.05)
        await talk.close()
        assert server.talk_bytes_received > 320

        # Alarms
        alarm_got = None
        async for evt in client.iter_alarms():
            alarm_got = evt
            break
        assert alarm_got is not None
        assert alarm_got["AlarmInfo"]["Event"] == "VideoMotion"

        # Reboot
        reb = await client.reboot()
        assert reb["Ret"] == 100
        assert server.reboot_count == 1
    finally:
        await client.close()
        await server.stop()


@pytest.mark.asyncio
async def test_client_bad_password_rejected() -> None:
    server = MockDVRIPServer(username="admin", password="correct")
    port = await server.start()
    client = DVRIPClient("127.0.0.1", port=port, username="admin", password="wrong", keepalive_interval=0)
    try:
        with pytest.raises(DVRIPError) as exc_info:
            await client.connect()
        assert exc_info.value.ret_code == 106
    finally:
        await client.close()
        await server.stop()
