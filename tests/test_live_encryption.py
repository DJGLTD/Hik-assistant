"""Tests for encrypted stream detection and RTSP track selection."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.hik_assistant import live_relay as relay


def packet(channel, extension=False):
    rtp = bytes([0x90 if extension else 0x80, 96]) + b"1234567890"
    if extension:
        rtp += b"\x40\x00\x00\x01abcd"
    rtp += b"\x65video"
    return b"$" + bytes([channel]) + len(rtp).to_bytes(2, "big") + rtp


def test_encryption_marker_validates_rtp_extension():
    assert relay.encrypted_rtp(packet(2, True))


async def test_relay_waits_for_keyframe_before_forwarding_audio(monkeypatch):
    ready = Mock()
    upstream = SimpleNamespace(code=None, on_ready=ready, rewrite_urls=lambda value: value)
    writer = SimpleNamespace(write=Mock(), drain=AsyncMock())
    session = relay._Session(upstream, writer, writer)
    session.video_channel, session.video_codec = 2, "hevc"

    def video(nal):
        frame = packet(2)
        return frame[:16] + bytes([nal, 1]) + frame[18:]

    config, dependent, key, audio = video(0x40), video(0x02), video(0x26), packet(0)
    messages = iter([audio, dependent, config, dependent, key, audio])

    async def read(_reader):
        try:
            return next(messages)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(relay, "read_message", read)
    with pytest.raises(EOFError):
        await session.responses(None)
    assert [call.args[0] for call in writer.write.call_args_list] == [config, key, audio]
    ready.assert_called_once()


async def test_encrypted_video_relay_preserves_clear_audio_only(monkeypatch):
    upstream = SimpleNamespace(code="verification", on_ready=None, rewrite_urls=lambda value: value)
    writer = SimpleNamespace(write=Mock(), drain=AsyncMock())
    session = relay._Session(upstream, writer, writer)
    session.video_channel = 2
    session.pending["1"] = (relay.Message("DESCRIBE rtsp://local/stream RTSP/1.0", []), False, False)
    clear_audio, encrypted_audio = packet(0), packet(0, True)
    messages = iter([
        relay.Message("RTSP/1.0 200 OK", [("CSeq", "1")],
                      b"v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=control:trackID=1\r\n"
                      b"m=audio 0 RTP/AVP 0\r\na=control:trackID=0\r\n"),
        packet(2), clear_audio, encrypted_audio,
    ])

    async def read(_reader):
        try:
            return next(messages)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(relay, "read_message", read)
    with pytest.raises(EOFError):
        await session.responses(None)
    written = [call.args[0] for call in writer.write.call_args_list]
    assert b"m=audio" in written[0]
    assert clear_audio in written and encrypted_audio not in written
    assert not relay.encrypted_rtp(packet(2))
    assert not relay.encrypted_rtp(packet(2, True)[:18])
    assert not relay.encrypted_rtp(b"$\x01\x00\x00")


@pytest.mark.parametrize(("encrypted", "state"), [(False, "clear"), (True, "encrypted")])
async def test_audio_diagnostics_follow_negotiated_track(monkeypatch, encrypted, state):
    upstream = SimpleNamespace(code=None, on_ready=None, rewrite_urls=lambda value: value)
    writer = SimpleNamespace(write=Mock(), drain=AsyncMock())
    session = relay._Session(upstream, writer, writer)
    describe = relay.Message("DESCRIBE rtsp://local/stream RTSP/1.0", [])
    audio = relay.Message("SETUP rtsp://local/stream/trackID=0 RTSP/1.0", [])
    video = relay.Message("SETUP rtsp://local/stream/trackID=1 RTSP/1.0", [])
    session.pending = {"1": (describe, False, False), "2": (audio, False, False),
                       "3": (video, False, False)}
    messages = iter([
        relay.Message("RTSP/1.0 200 OK", [("CSeq", "1")],
                      b"v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=control:trackID=1\r\n"
                      b"m=audio 0 RTP/AVP 0\r\na=control:trackID=0\r\n"),
        relay.Message("RTSP/1.0 200 OK", [("CSeq", "2"), ("Transport", "interleaved=0-1")]),
        relay.Message("RTSP/1.0 200 OK", [("CSeq", "3"), ("Transport", "interleaved=2-3")]),
        packet(2), packet(0, encrypted),
    ])

    async def read(_reader):
        try:
            return next(messages)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(relay, "read_message", read)
    with pytest.raises(EOFError):
        await session.responses(None)
    assert upstream.audio_status == {"state": state, "codec": "PCMU"}
    written = [call.args[0] for call in writer.write.call_args_list]
    assert (packet(0, encrypted) in written) is not encrypted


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
