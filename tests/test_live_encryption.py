"""Tests for encrypted stream detection and RTSP track selection."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.hikvision_next import live_relay as relay


def packet(channel, extension=False):
    rtp = bytes([0x90 if extension else 0x80, 96]) + b"1234567890"
    if extension:
        rtp += b"\x40\x00\x00\x01abcd"
    rtp += b"\x65video"
    return b"$" + bytes([channel]) + len(rtp).to_bytes(2, "big") + rtp


def test_encryption_marker_validates_rtp_extension():
    assert relay.encrypted_rtp(packet(2, True))
    assert not relay.encrypted_rtp(packet(2))
    assert not relay.encrypted_rtp(packet(2, True)[:18])
    assert not relay.encrypted_rtp(b"$\x01\x00\x00")


@pytest.mark.parametrize("encrypted", [False, True])
async def test_video_track_detects_missing_code_without_confusing_audio(monkeypatch, encrypted):
    ready = Mock()
    upstream = SimpleNamespace(code=None, on_ready=ready, rewrite_urls=lambda value: value)
    writer = SimpleNamespace(write=Mock(), drain=AsyncMock())
    session = relay._Session(upstream, writer, writer)
    describe = relay.Message("DESCRIBE rtsp://local/stream RTSP/1.0", [])
    audio = relay.Message("SETUP rtsp://local/stream/trackID=0 RTSP/1.0", [])
    video = relay.Message("SETUP rtsp://local/stream/trackID=1 RTSP/1.0", [])
    session.pending = {"1": (describe, False, False), "2": (audio, False, False),
                       "3": (video, False, False)}
    messages = iter([
        relay.Message("RTSP/1.0 200 OK", [("CSeq", "1")],
                      b"v=0\r\nm=audio 0 RTP/AVP 0\r\na=control:trackID=0\r\n"
                      b"m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=control:trackID=1\r\n"),
        relay.Message("RTSP/1.0 200 OK", [("CSeq", "2"), ("Transport", "interleaved=0-1")]),
        relay.Message("RTSP/1.0 200 OK", [("CSeq", "3"), ("Transport", "interleaved=2-3")]),
        packet(0), packet(2, encrypted),
    ])

    async def read(_reader):
        try:
            return next(messages)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(relay, "read_message", read)
    if encrypted:
        with pytest.raises(relay.LiveRejected, match="verification code"):
            await session.responses(None)
        ready.assert_not_called()
    else:
        with pytest.raises(EOFError):
            await session.responses(None)
        ready.assert_called_once()
    assert session.video_channel == 2
