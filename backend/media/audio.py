"""Pure-Python ITU-T G.711 A-law codec for two-way camera talk (OPTalk 8kHz mono).

Avoids deprecated stdlib `audioop` so it works identically on Python 3.12, 3.13, and newer.
"""

from __future__ import annotations

import struct


def _linear_to_alaw_sample(sample: int) -> int:
    sign = 0x00 if sample >= 0 else 0x80
    if sample < 0:
        sample = -sample - 1
    if sample > 32767:
        sample = 32767

    if sample >= 256:
        exponent = 7
        mask = 0x4000
        while exponent > 1 and not (sample & mask):
            exponent -= 1
            mask >>= 1
        mantissa = (sample >> (exponent + 3)) & 0x0F
        alaw = (exponent << 4) | mantissa
    else:
        alaw = sample >> 4

    return (alaw | sign) ^ 0x55


def _alaw_to_linear_sample(alaw: int) -> int:
    val = alaw ^ 0x55
    sign = val & 0x80
    exponent = (val & 0x70) >> 4
    mantissa = val & 0x0F
    if exponent == 0:
        sample = (mantissa << 4) + 8
    elif exponent == 1:
        sample = (mantissa << 4) + 0x108
    else:
        sample = ((mantissa << 4) + 0x108) << (exponent - 1)
    return -sample if sign else sample


_DECODE_TABLE: tuple[int, ...] = tuple(_alaw_to_linear_sample(i) for i in range(256))


def pcm16_to_alaw(pcm16_le: bytes) -> bytes:
    """Convert little-endian signed 16-bit PCM bytes to G.711 A-law bytes."""
    count = len(pcm16_le) // 2
    if count == 0:
        return b""
    samples = struct.unpack_from(f"<{count}h", pcm16_le)
    return bytes(_linear_to_alaw_sample(s) for s in samples)


def alaw_to_pcm16(alaw_bytes: bytes) -> bytes:
    """Convert G.711 A-law bytes to little-endian signed 16-bit PCM bytes."""
    if not alaw_bytes:
        return b""
    return struct.pack(f"<{len(alaw_bytes)}h", *(_DECODE_TABLE[b] for b in alaw_bytes))
