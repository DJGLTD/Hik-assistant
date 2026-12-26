"""Tests for continuous video conversion."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import io
import subprocess

import pytest

from custom_components.hik_assistant.transcode import (
    TranscodeRelay, dashboard_stream, needs_h264, quality_stream, stream_quality, tune_recording_worker,
)


def test_live_parts_preserve_global_settings_and_keyframe_window():
    from homeassistant.components.stream.core import StreamSettings
    from custom_components.hik_assistant.transcode import tune_live_worker

    settings = StreamSettings(ll_hls=True, min_segment_duration=5.9, part_target_duration=1,
                              hls_advance_part_limit=3, hls_part_timeout=2)
    worker = SimpleNamespace(_stream_settings=settings)
    tune_live_worker(worker)
    assert settings.part_target_duration == 1
    assert worker._stream_settings.min_segment_duration == 5.9
    assert worker._stream_settings.part_target_duration == 2 / 15
    assert worker._stream_settings.hls_advance_part_limit == 23
    for enabled, part in ((False, 1), (True, 0.1)):
        settings.ll_hls = enabled
        settings.part_target_duration = part
        worker._stream_settings = settings
        tune_live_worker(worker)
        assert worker._stream_settings is settings
    tune_live_worker(SimpleNamespace())
    original = {"timeout": "10000000"}
    worker.pyav_options = original
    tune_live_worker(worker)
    assert "analyzeduration" not in worker.pyav_options
    tune_live_worker(worker, relayed=True)
    assert worker.pyav_options == {**original, "analyzeduration": "350000"}
    assert "analyzeduration" not in original
    worker.pyav_options = {"analyzeduration": "250000"}
    tune_live_worker(worker, relayed=True)
    assert worker.pyav_options["analyzeduration"] == "250000"


def test_recording_tuning_is_local_and_preserves_shorter_settings():
    from homeassistant.components.stream.core import StreamSettings

    settings = StreamSettings(ll_hls=True, min_segment_duration=5.9, part_target_duration=1,
                              hls_advance_part_limit=3, hls_part_timeout=2)
    options = {"timeout": "10000000"}
    worker = SimpleNamespace(_stream_settings=settings, pyav_options=options)
    tune_recording_worker(worker)
    assert settings.min_segment_duration == 5.9
    assert options == {"timeout": "10000000"}
    assert worker._stream_settings.min_segment_duration == 2.9
    tune_recording_worker(worker, short_lead=True)
    assert worker._stream_settings.min_segment_duration == 1.9
    assert worker._stream_settings.part_target_duration == 0.2
    assert worker._stream_settings.hls_advance_part_limit == 15
    assert settings.part_target_duration == 1
    assert worker.pyav_options == {"timeout": "10000000", "analyzeduration": "350000"}
    worker._stream_settings.min_segment_duration = 1.9
    tune_recording_worker(worker)
    assert worker._stream_settings.min_segment_duration == 1.9
    tune_recording_worker(SimpleNamespace())


def test_dashboard_stream_prefers_enabled_h264_secondary():
    main = SimpleNamespace(codec="H.265", enabled=True)
    disabled = SimpleNamespace(codec="H.264", enabled=False)
    secondary = SimpleNamespace(codec="H.264", enabled=True)
    assert dashboard_stream([main, disabled, secondary]) is secondary
    assert dashboard_stream([main, disabled]) is main
    assert dashboard_stream([main, secondary], prefer_secondary=False) is main
    assert dashboard_stream([secondary, main]) is secondary


def test_dashboard_stream_prefers_substream_over_transcoded_stream():
    main = SimpleNamespace(codec="H.265", enabled=True, type_id=1)
    sub = SimpleNamespace(codec="H.265", enabled=True, type_id=2)
    transcoded = SimpleNamespace(codec="H.264", enabled=True, type_id=4)
    assert dashboard_stream([main, sub, transcoded]) is sub
    sub.enabled = False
    assert dashboard_stream([main, sub, transcoded]) is transcoded
    assert dashboard_stream([main, sub, transcoded], prefer_secondary=False) is main


def test_automatic_view_uses_substream_for_h264_cameras_too():
    main = SimpleNamespace(codec="H.264", enabled=True, type_id=1)
    sub = SimpleNamespace(codec="H.264", enabled=True, type_id=2)
    assert dashboard_stream([main, sub]) is sub
    assert dashboard_stream([main, sub], prefer_secondary=False) is main


def test_quality_selection_reports_the_stream_actually_used():
    main = SimpleNamespace(type_id=1, enabled=True)
    sub = SimpleNamespace(type_id=2, enabled=True)
    assert quality_stream([sub, main], "main") is main
    assert quality_stream([main, sub], "sub") is sub
    assert stream_quality(sub) == "sub"
    sub.enabled = False
    assert quality_stream([main, sub], "sub") is main
    assert stream_quality(main) == "main"


@pytest.mark.parametrize("codec,expected", [
    ("H.265", True), ("HEVC", True), ("H265+", True), ("H.264", False), (None, False),
])
def test_browser_conversion_selection(codec, expected):
    assert needs_h264(codec) is expected


@pytest.mark.parametrize("chunks", [[b"transport-stream", b""], [b""]])
@pytest.mark.parametrize("recording", [False, True])
async def test_conversion_uses_video_only_even_when_decoding_fails(monkeypatch, chunks, recording):
    relay = TranscodeRelay("ffmpeg", "rtsp://127.0.0.1/camera", recording=recording)
    process = SimpleNamespace(
        stdout=SimpleNamespace(read=AsyncMock(side_effect=chunks)),
        stderr=SimpleNamespace(read=AsyncMock(return_value=b"")),
        returncode=0,
    )
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr("asyncio.create_subprocess_exec", spawn)
    reader = SimpleNamespace(readuntil=AsyncMock(
        return_value=f"GET /{relay.token} HTTP/1.1\r\n\r\n".encode()))
    writer = SimpleNamespace(write=MagicMock(), drain=AsyncMock(), close=MagicMock(), wait_closed=AsyncMock())
    await relay._accept(reader, writer)
    spawn.assert_awaited_once()
    args = spawn.await_args.args
    assert args[args.index("-analyzeduration") + 1] == ("350000" if recording else "500000")
    assert "rtsp://127.0.0.1/camera" in args
    assert "0:a:0?" in args and "-an" not in args
    assert "-xerror" not in args and "explode" not in args and "image2pipe" not in args
    writer.close.assert_called_once()


@pytest.mark.parametrize("frames", ["0", "2"])
def test_audio_conversion_preserves_video_and_outputs_aac(tmp_path, frames):
    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    source = tmp_path / "source.mkv"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000",
                    "-t", "2", "-c:v", "libx264", "-bf", frames, "-c:a", "pcm_alaw", str(source)], check=True)
    relay = TranscodeRelay(ffmpeg, str(source), copy_video=True)
    args = relay.output_arguments()
    assert args[args.index("-c:v") + 1] == "copy"
    result = subprocess.run([ffmpeg, "-v", "error", "-i", str(source), *args],
                            check=True, capture_output=True)
    info = subprocess.run([ffmpeg, "-i", "pipe:0", "-f", "null", "-"], input=result.stdout,
                          capture_output=True).stderr.decode(errors="replace")
    assert "Video: h264" in info
    assert "Audio: aac" in info
    import av
    with av.open(io.BytesIO(result.stdout)) as stream:
        assert stream.streams.video[0].name == "h264"
        assert stream.streams.audio[0].name == "aac"
        assert stream.streams.audio[0].profile is not None
        audio = [packet.dts for packet in stream.demux(audio=0) if packet.dts is not None]
        assert len(audio) > 2 and 0 <= audio[0] < 90000
        assert audio == sorted(audio)
