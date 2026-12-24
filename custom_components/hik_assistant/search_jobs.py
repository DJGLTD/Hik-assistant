"""Bounded, cancellable recorder searches owned by a Home Assistant user."""

import asyncio
from uuid import uuid4


class SearchBusyError(Exception):
    """The recorder search queue is full."""


class SearchJobs:
    """Keep searches alive between requests and release abandoned recorder tasks."""

    def __init__(self):
        self.jobs = {}
        self.retiring = {}

    def start(self, owner, factory, metadata):
        """Start a search after checking capacity. The factory creates the coroutine."""
        running = [job for job in (*self.jobs.values(), *self.retiring.values()) if not job["task"].done()]
        if len(running) >= 8 or sum(j["owner"] == owner for j in running) >= 2:
            raise SearchBusyError("Too many searches are already running. Cancel a search or try again later.")
        # Keep completed results available for polling without blocking new work.
        # Evict the oldest completed results when the retention bounds are reached.
        completed = [token for token, job in self.jobs.items() if job["task"].done()]
        owned = [token for token in completed if self.jobs[token]["owner"] == owner]
        for token in owned[:max(0, len(owned) - 3)]:
            self.remove(token)
        completed = [token for token in completed if token in self.jobs]
        for token in completed[:max(0, len(completed) - 15)]:
            self.remove(token)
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
                # Cancellation may still be waiting for a recorder task ID so
                # it can delete the remote task. Count and drain that work.
                self.retiring[token] = job
                job["task"].add_done_callback(lambda _task: self.retiring.pop(token, None))
                job["task"].cancel()

    def close(self):
        """Cancel all jobs on Home Assistant shutdown."""
        for token in list(self.jobs):
            self.remove(token)

    async def close_entry(self, entry_id):
        """Cancel and drain searches using a recorder before it unloads."""
        tasks = []
        for token, job in list(self.jobs.items()):
            if job.get("entry") == entry_id or any(
                    scope[0] == entry_id for scope in job.get("scopes", ())):
                tasks.append(job["task"])
                self.remove(token)
        for job in list(self.retiring.values()):
            if job.get("entry") == entry_id or any(
                    scope[0] == entry_id for scope in job.get("scopes", ())):
                tasks.append(job["task"])
        if tasks:
            await asyncio.gather(*set(tasks), return_exceptions=True)
