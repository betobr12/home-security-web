"""Unit tests for DVRIP binary packet framing, Sofia MD5 hash, media demuxer, and G.711A audio."""

from __future__ import annotations

import struct

import pytest

from backend.dvrip.constants import MEDIA_MAGIC_AUDIO, MsgID
from backend.dvrip.mock_server import _SAMPLE_H264_IFRAME, _SAMPLE_H264_PFRAME, wrap_mock_iframe, wrap_mock_pframe
from backend.dvrip.protocol import (
    MediaDemuxer,
    decode_packet_header,
    encode_packet,
    parse_session_id,
    sofia_hash,
    wrap_g711a_talk_frame,
)
from backend.media.audio import alaw_to_pcm16, pcm16_to_alaw


def test_sofia_hash_known_vectors() -> None:
    # Well-known Xiongmai Sofia MD5 hashes:
    # Empty password "" -> "tlJwpbo6", "admin" -> "6QNMIQGe"
    assert sofia_hash("") == "tlJwpbo6"
    assert sofia_hash("admin") == "6QNMIQGe"
    assert len(sofia_hash("123456")) == 8


def test_packet_encode_decode_roundtrip() -> None:
    payload = {"Name": "KeepAlive", "SessionID": "0x00000012"}
    wire = encode_packet(MsgID.KEEPALIVE_REQ, payload, session_id=0x12, sequence=7)
    version, sid, seq, total, cur, msg_id, data_len = decode_packet_header(wire[:20])
    assert version == 0
    assert sid == 0x12
    assert seq == 7
    assert total == 0
    assert cur == 0
    assert msg_id == MsgID.KEEPALIVE_REQ
    assert data_len == len(wire) - 20
    assert b'"KeepAlive"' in wire[20:]


def test_invalid_header_magic_rejected() -> None:
    bad = b"\x00" * 20
    with pytest.raises(ValueError):
        decode_packet_header(bad)


def test_parse_session_id() -> None:
    assert parse_session_id("0x0000001A") == 0x1A
    assert parse_session_id(42) == 42
    assert parse_session_id(None) == 0


def test_media_demuxer_split_chunks_and_audio() -> None:
    iframe = wrap_mock_iframe(_SAMPLE_H264_IFRAME, width=1920, height=1080, fps=25, ts=12345)
    pframe = wrap_mock_pframe(_SAMPLE_H264_PFRAME)
    aframe = wrap_g711a_talk_frame(b"\xd5" * 160)
    combined = b"\x99\x88" + iframe + pframe + aframe

    demuxer = MediaDemuxer()
    frames = []
    # Feed byte-by-byte in awkward 7-byte slices to test cross-packet reassembly
    for i in range(0, len(combined), 7):
        frames.extend(demuxer.feed(combined[i : i + 7]))

    assert len(frames) == 3
    assert frames[0].kind == "video_i"
    assert frames[0].codec == "h264"
    assert frames[0].width == 1920
    assert frames[0].height == 1080
    assert frames[0].fps == 25
    assert frames[0].data == _SAMPLE_H264_IFRAME

    assert frames[1].kind == "video_p"
    assert frames[1].data == _SAMPLE_H264_PFRAME

    assert frames[2].kind == "audio"
    assert frames[2].codec == "g711a"
    assert len(frames[2].data) == 160


def test_g711a_pcm16_roundtrip() -> None:
    samples = [0, 500, -500, 4000, -4000, 16000, -16000, 30000, -30000]
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    alaw = pcm16_to_alaw(pcm)
    assert len(alaw) == len(samples)
    decoded = struct.unpack(f"<{len(samples)}h", alaw_to_pcm16(alaw))
    for orig, dec in zip(samples, decoded):
        # G.711A is logarithmic companding (~12-bit dynamic accuracy)
        assert abs(orig - dec) <= max(64, abs(orig) * 0.08)
