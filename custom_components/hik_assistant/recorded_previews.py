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

    async def frame(self, entry, channel, stamp):
        """Return a frame from the recording at the event time."""
        key = (entry.entry_id, channel, stamp)
        cached = self.cache.get(key)
        if cached and cached[0] > monotonic():
            self.cache.move_to_end(key)
            if cached[1] is None:
                raise ValueError("Recorded preview unavailable")
            return cached[1]
        task = self.pending.get(key)
        if task is None:
            task = asyncio.create_task(self._extract(key, entry, channel, stamp))
            self.pending[key] = task
            task.add_done_callback(lambda _: self.pending.pop(key, None))
        return await asyncio.shield(task)

    async def _extract(self, key, entry, channel, stamp):
        from .presence import recorded_event_image

        image = None
        try:
            async with self.slots:
                image = await recorded_event_image(self.hass, entry.runtime_data, channel, stamp)
                if not image or not image.startswith(b"\xff\xd8") or len(image) > 8 * 1024 * 1024:
                    image = None
                    raise ValueError("Recorded preview unavailable")
                return image
        finally:
            self.cache[key] = (monotonic() + (300 if image else 30), image)
            self.cache.move_to_end(key)
            while len(self.cache) > 32 or sum(len(v[1] or b"") for v in self.cache.values()) > 32 * 1024 * 1024:
                self.cache.popitem(last=False)
