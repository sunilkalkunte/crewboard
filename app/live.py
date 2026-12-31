"""Tells open pages that Crewboard is live, and that the Board may have changed."""

import asyncio
from collections.abc import AsyncIterator, Callable

from starlette.concurrency import run_in_threadpool

from app.reader import watch
from app.store import Store

PAUSE = 2  # seconds between checks
BEAT = 1  # seconds to wait for a slow check before saying that Crewboard is still there


class Live:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.running: asyncio.Task[object] | None = None

    async def look(self) -> object:
        """One check of everything the Board is built from."""
        repos = self.store.repos()
        return await run_in_threadpool(lambda: [(repo, watch(repo.path)) for repo in repos])

    def check(self) -> asyncio.Task[object]:
        # Shared by all streams, so that a check that hangs does not take a thread for each.
        if self.running is None or self.running.done():
            self.running = asyncio.create_task(self.look())
        return self.running

    async def events(self, alive: Callable[[], bool]) -> AsyncIterator[str]:
        """ "changed" or "same" for a completed check, "waiting" for one that is slow or failed."""
        seen: object = None  # so that the first check counts as a change
        check = self.check()
        while alive():
            done, _ = await asyncio.wait({check}, timeout=BEAT)
            if not alive():
                break
            if not done or check.cancelled() or check.exception():
                word = "waiting"
            else:
                word = "same" if check.result() == seen else "changed"
                seen = check.result()
            yield f"data: {word}\n\n"
            if done:
                await asyncio.sleep(PAUSE)
                check = self.check()
