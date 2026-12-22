"""Tests for the initial RTP keyframe gate."""

import pytest

from custom_components.hik_assistant.live_relay import video_packet_kind


def rtp(payload, extension=b"", csrc=b""):
    header = bytes([0x80 | (0x10 if extension else 0) | (len(csrc) // 4), 96]) + bytes(10)
    packet = header + csrc + extension + payload
    return b"$\x00" + len(packet).to_bytes(2, "big") + packet


@pytest.mark.parametrize("codec,payload,kind", [
    ("h264", b"\x65abc", "key"),
    ("h264", b"\x67abc", "config"),
    ("h264", b"\x41abc", "other"),
    ("h264", b"\x7c\x85abc", "key"),
    ("h264", b"\x7c\x45abc", "other"),
    ("h264", b"\x78\x00\x02\x67a\x00\x02\x65b", "key"),
    ("hevc", b"\x26\x01abc", "key"),
    ("hevc", b"\x40\x01abc", "config"),
    ("hevc", b"\x02\x01abc", "other"),
    ("hevc", b"\x62\x01\x93abc", "key"),
    ("hevc", b"\x62\x01\x53abc", "other"),
    ("hevc", b"\x60\x01\x00\x02\x40\x01\x00\x02\x26\x01", "key"),
    ("hevc", b"\x60\x01\x00\x20x", "other"),
    ("unknown", b"abc", "unknown"),
])
def test_video_packet_kind(codec, payload, kind):
    assert video_packet_kind(rtp(payload), codec) == kind


def test_video_packet_kind_skips_csrc_and_extensions():
    packet = rtp(b"\x65abc", b"\x40\x00\x00\x01abcd", b"1234")
    assert video_packet_kind(packet, "h264") == "key"
    assert video_packet_kind(packet[:12], "h264") == "other"
