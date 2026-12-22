"""Bounded storage for notification images that survives Home Assistant restarts."""

import base64
import binascii
from datetime import UTC, datetime
from time import time
from uuid import uuid4

MAX_IMAGE = 8 * 1024 * 1024
MAX_BYTES = 64 * 1024 * 1024
MAX_ITEMS = 512
RETENTION = 48 * 60 * 60


def snapshot_stamp(value):
    """Normalize timezone-aware event timestamps for exact matching."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(UTC).isoformat() if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


class EventSnapshots:
    """Keep recent JPEGs in a separate Home Assistant storage file."""

    def __init__(self, store):
        self.store = store
        self.entries = {}

    def _prune(self):
        now = time()
        self.entries = {key: value for key, value in self.entries.items() if value["expires"] > now}
        while (len(self.entries) > MAX_ITEMS
               or sum(value["size"] for value in self.entries.values()) > MAX_BYTES):
            self.entries.pop(next(iter(self.entries)))

    def _save(self):
        self.store.async_delay_save(lambda: {"entries": self.entries}, 1)

    def cleanup(self):
        """Remove expired images from memory and persistent storage."""
        count = len(self.entries)
        self._prune()
        if len(self.entries) != count:
            self._save()

    async def load(self):
        """Restore valid, unexpired records from storage."""
        data = await self.store.async_load() or {}
        records = data.get("entries", {})
        if not isinstance(records, dict):
            return
        for token, record in records.items():
            if not isinstance(token, str) or not isinstance(record, dict):
                continue
            image = record.get("image")
            if (not isinstance(image, str) or len(image) > (MAX_IMAGE + 2) // 3 * 4
                    or not isinstance(record.get("expires"), (int, float))
                    or not isinstance(record.get("entry"), str)
                    or not isinstance(record.get("channel"), int)):
                continue
            self.entries[token] = {**record, "size": len(image) // 4 * 3 - len(image) + len(image.rstrip("="))}
        self.cleanup()

    def put(self, image, entry, channel, stamp=None):
        """Store a JPEG and return its unpredictable lookup token."""
        if not image.startswith(b"\xff\xd8") or len(image) > MAX_IMAGE:
            raise ValueError("Invalid event image")
        token = str(uuid4())
        self.entries[token] = {
            "image": base64.b64encode(image).decode("ascii"), "size": len(image),
            "entry": entry, "channel": int(channel), "expires": time() + RETENTION,
            "stamp": snapshot_stamp(stamp),
        }
        self._prune()
        self._save()
        return token

    def event_index(self, entry, channel):
        """Index retained event images without decoding their JPEG data."""
        now = time()
        return {record["stamp"]: token for token, record in self.entries.items()
                if record.get("entry") == entry and record.get("channel") == channel
                and record.get("stamp") and record["expires"] > now}

    def get(self, token):
        """Return the image and its camera metadata while it is retained."""
        record = self.entries.get(token)
        if not record:
            return None
        if record["expires"] <= time():
            self.entries.pop(token)
            self._save()
            return None
        try:
            image = base64.b64decode(record["image"], validate=True)
        except (ValueError, binascii.Error):
            return None
        if not image.startswith(b"\xff\xd8"):
            return None
        return {**record, "image": image}
