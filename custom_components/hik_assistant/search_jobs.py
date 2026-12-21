"""Bounded, cancellable recorder searches owned by a Home Assistant user."""

import asyncio
from uuid import uuid4


class SearchBusyError(Exception):
    """The recorder search queue is full."""


class SearchJobs:
    """Keep searches alive between requests and release abandoned recorder tasks."""

    def __init__(self):
        self.jobs = {}

    def start(self, owner, factory, metadata):
        """Start a search after checking capacity. The factory creates the coroutine."""
        if len(self.jobs) >= 8 or sum(j["owner"] == owner for j in self.jobs.values()) >= 2:
            raise SearchBusyError("Too many searches are already running. Cancel a search or try again later.")
        token = str(uuid4())
        loop = asyncio.get_running_loop()
        task = loop.create_task(factory())
        expiry = loop.call_later(600, self.remove, token)
        self.jobs[token] = {"owner": owner, "task": task, "expiry": expiry, **metadata}
        # Retrieve exceptions even when a browser disconnects before polling.
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        return token

    def get(self, token, owner):
        """Return a job only to its owner."""
        job = self.jobs.get(token) if isinstance(token, str) else None
        return job if job and job["owner"] == owner else None

    def remove(self, token):
        """Cancel unfinished work so the recorder adapter can delete its task."""
        job = self.jobs.pop(token, None)
        if job:
            job["expiry"].cancel()
            if not job["task"].done():
                job["task"].cancel()

    def close(self):
        """Cancel all jobs on Home Assistant shutdown."""
        for token in list(self.jobs):
            self.remove(token)
