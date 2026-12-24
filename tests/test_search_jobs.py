"""Tests for background recorder search lifecycle and ownership."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.hik_assistant import explorer
from custom_components.hik_assistant.search_jobs import SearchBusyError, SearchJobs


def test_search_jobs_cancel_and_limit():
    async def run():
        jobs = SearchJobs()
        cleaned = []

        async def search():
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.append(True)

        first = jobs.start("alice", search, {"channel": 1})
        second = jobs.start("alice", search, {})
        assert jobs.get(first, "bob") is None
        assert jobs.get(first, "alice")["channel"] == 1
        with pytest.raises(SearchBusyError):
            jobs.start("alice", search, {})
        await asyncio.sleep(0)
        tasks = [jobs.get(token, "alice")["task"] for token in (first, second)]
        jobs.remove(first)
        jobs.close()
        await asyncio.gather(*tasks, return_exceptions=True)
        assert len(cleaned) == 2
        assert not jobs.jobs

    asyncio.run(run())


async def test_poll_rechecks_owner_and_permissions():
    jobs = SearchJobs()
    user = SimpleNamespace(id="alice", is_admin=False)
    ex = SimpleNamespace(search_jobs=jobs, data={"policy": {}}, attach_images=Mock())

    async def search():
        return {"matchResults": []}

    token = jobs.start(user.id, search, {"entry": "nvr", "channel": 1, "channels": [1],
        "permission": "acuseek", "target": None, "scopes": [("nvr", 1, "acuseek")]})
    await jobs.get(token, user.id)["task"]

    class Request(dict):
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "search_poll", "token": token}

    view = explorer.ExplorerView(ex)
    with pytest.raises(explorer.web.HTTPNotFound):
        await view.post(Request({explorer.KEY_HASS_USER: SimpleNamespace(id="bob", is_admin=True)}))
    with pytest.raises(explorer.web.HTTPForbidden):
        await view.post(Request({explorer.KEY_HASS_USER: user}))
    assert not jobs.jobs
    ex.attach_images.assert_not_called()


def test_completed_search_remains_available_until_consumed():
    async def run():
        jobs = SearchJobs()

        async def search():
            return {"matches": [1]}

        token = jobs.start("alice", search, {})
        task = jobs.get(token, "alice")["task"]
        assert await task == {"matches": [1]}
        assert jobs.get(token, "alice")["task"].result() == {"matches": [1]}
        jobs.remove(token)
        assert jobs.get(token, "alice") is None

    asyncio.run(run())


async def test_completed_searches_do_not_block_new_jobs_and_retention_is_bounded():
    jobs = SearchJobs()

    async def search():
        return {"matches": [1]}

    tokens = []
    for _ in range(20):
        token = jobs.start("alice", search, {})
        tokens.append(token)
        await jobs.get(token, "alice")["task"]
    assert len(jobs.jobs) <= 4
    assert jobs.get(tokens[0], "alice") is None
    assert jobs.get(tokens[-1], "alice")["task"].result() == {"matches": [1]}
    jobs.close()


async def test_recorder_unload_drains_search_cleanup_and_preserves_other_recorders():
    jobs = SearchJobs()
    started, cleaned = asyncio.Event(), asyncio.Event()

    async def search():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned.set()

    first = jobs.start("alice", search, {"entry": "a", "scopes": [("a", 1, "acusearch")]})
    second = jobs.start("bob", search, {"entry": "b", "scopes": [("b", 1, "acusearch"),
                                                                    ("a", 2, "playback")]})
    third = jobs.start("carol", search, {"entry": "c", "scopes": [("c", 1, "acusearch")]})
    await started.wait()
    await jobs.close_entry("a")
    assert cleaned.is_set()
    assert jobs.get(first, "alice") is None
    assert jobs.get(second, "bob") is None
    remaining = jobs.get(third, "carol")["task"]
    assert not remaining.done()
    jobs.close()
    await asyncio.gather(remaining, return_exceptions=True)


async def test_cancelled_searches_count_until_cleanup_finishes():
    jobs = SearchJobs()
    started, cleaning, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def search():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await finish.wait()

    token = jobs.start("alice", search, {"entry": "rec"})
    await started.wait()
    jobs.remove(token)
    await cleaning.wait()
    second = jobs.start("alice", search, {"entry": "rec"})
    with pytest.raises(SearchBusyError):
        jobs.start("alice", search, {"entry": "rec"})
    closing = asyncio.create_task(jobs.close_entry("rec"))
    await asyncio.sleep(0)
    assert not closing.done()
    finish.set()
    await closing
    assert not jobs.retiring
    assert jobs.get(second, "alice") is None
