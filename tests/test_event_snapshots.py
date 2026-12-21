"""Tests for retained notification images."""

from copy import deepcopy

import pytest

from custom_components.hikvision_next import event_snapshots as snapshots


class FakeStore:
    def __init__(self):
        self.data = None
        self.save = None

    def async_delay_save(self, callback, delay):
        self.save = callback

    def flush(self):
        if self.save:
            self.data = deepcopy(self.save())

    async def async_load(self):
        return deepcopy(self.data)


async def test_restart_expiry_and_metadata(monkeypatch):
    now = [1000]
    monkeypatch.setattr(snapshots, "time", lambda: now[0])
    store = FakeStore()
    cache = snapshots.EventSnapshots(store)
    token = cache.put(b"\xff\xd8\xfftest", "entry", 2)
    store.flush()
    restored = snapshots.EventSnapshots(store)
    await restored.load()
    assert restored.get(token)["image"] == b"\xff\xd8\xfftest"
    assert restored.get(token)["channel"] == 2
    now[0] += snapshots.RETENTION
    assert restored.get(token) is None
    store.flush()
    assert not store.data["entries"]


async def test_eviction_and_invalid_images(monkeypatch):
    monkeypatch.setattr(snapshots, "MAX_ITEMS", 2)
    store = FakeStore()
    cache = snapshots.EventSnapshots(store)
    first = cache.put(b"\xff\xd8a", "entry", 1)
    second = cache.put(b"\xff\xd8b", "entry", 1)
    third = cache.put(b"\xff\xd8c", "entry", 1)
    assert cache.get(first) is None
    assert cache.get(second) and cache.get(third)
    with pytest.raises(ValueError):
        cache.put(b"<error/>", "entry", 1)
    store.flush()
    store.data["entries"][second]["image"] = "invalid!"
    restored = snapshots.EventSnapshots(store)
    await restored.load()
    assert restored.get(second) is None
    assert restored.get(third)
