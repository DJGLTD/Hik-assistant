"""Bounded, shared recorded-event preview extraction."""

import asyncio
from collections import OrderedDict
from time import monotonic


class RecordedPreviews:
    """Share extraction work and briefly cache results and failures."""

    def __init__(self, hass):
        self.hass = hass
        self.cache = OrderedDict()
        self.pending = {}
        self.slots = asyncio.Semaphore(2)

    async def frame(self, entry, channel, stamp, *, retry=False):
        """Return a frame from the recording at the event time."""
        key = (entry.entry_id, channel, stamp)
        cached = self.cache.get(key)
        if cached and cached[0] > monotonic() and (cached[1] is not None or not retry):
            self.cache.move_to_end(key)
            if cached[1] is None:
                raise ValueError("Recorded preview unavailable")
            return cached[1]
        task = self.pending.get(key)
        if task is None:
            task = asyncio.create_task(self._extract(key, entry, channel, stamp))
            self.pending[key] = task
            def finished(done):
                if self.pending.get(key) is done:
                    self.pending.pop(key, None)
            task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def _extract(self, key, entry, channel, stamp):
        from .presence import recorded_event_image

        image = None
        cancelled = False
        try:
            async with self.slots:
                image = await recorded_event_image(self.hass, entry.runtime_data, channel, stamp)
                if not image or not image.startswith(b"\xff\xd8") or len(image) > 8 * 1024 * 1024:
                    image = None
                    raise ValueError("Recorded preview unavailable")
                return image
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if not cancelled:
                self._cache_result(key, image)

    def _cache_result(self, key, image):
        """Store bounded successful or failed extraction results."""
        self.cache[key] = (monotonic() + (300 if image else 30), image)
        self.cache.move_to_end(key)
        while len(self.cache) > 32 or sum(len(v[1] or b"") for v in self.cache.values()) > 32 * 1024 * 1024:
            self.cache.popitem(last=False)

    def close_entry(self, entry_id):
        """Cancel detached extraction work when its recorder unloads."""
        for key, task in list(self.pending.items()):
            if key[0] == entry_id:
                task.cancel()
                self.pending.pop(key, None)
        for key in list(self.cache):
            if key[0] == entry_id:
                self.cache.pop(key, None)
