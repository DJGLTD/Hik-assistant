"""Exercise diagnostic dispatch without connecting to a recorder."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from scripts import probe_acuseek


async def test_face_probe_uses_current_picture_search(monkeypatch, capsys):
    events = [{"targetType": "face", "image": {"filePath": "/picture?test=1"}}]
    monkeypatch.setattr(probe_acuseek, "indexed_events", AsyncMock(return_value=events))
    search = AsyncMock(return_value={"totalMatches": 2})
    monkeypatch.setattr(probe_acuseek, "picture_search", search)
    args = SimpleNamespace(host="http://recorder", username="test", channel=1,
                           mode="face-check", minutes=60, timeout=10)
    assert await probe_acuseek.probe(args, "test") == 0
    assert search.await_args.args[1] == {"target": {"type": "face"}, "path": "/picture?test=1"}
    assert "Matches: 2" in capsys.readouterr().out


async def test_face_probe_reports_missing_images(monkeypatch, capsys):
    monkeypatch.setattr(probe_acuseek, "indexed_events", AsyncMock(return_value=[]))
    search = AsyncMock()
    monkeypatch.setattr(probe_acuseek, "picture_search", search)
    args = SimpleNamespace(host="http://recorder", username="test", channel=1,
                           mode="face-check", minutes=60, timeout=10)
    assert await probe_acuseek.probe(args, "test") == 1
    search.assert_not_awaited()
    assert "No indexed face image" in capsys.readouterr().out
