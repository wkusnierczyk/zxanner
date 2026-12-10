"""Runs jobs, one at a time on each device, and tells whoever listens how they are doing."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import defaultdict, deque
from collections.abc import AsyncGenerator, Sequence

from zxanner_core.app import Application
from zxanner_core.records import JobRecord, JobState
from zxanner_core.runner import Event

from zxanner_service.errors import Busy

log = logging.getLogger(__name__)

#: Seconds between signs of life on a quiet event stream, so that a dead connection is noticed.
KEEP_ALIVE = 15.0


class Jobs:
    def __init__(self, app: Application) -> None:
        self.app = app
        self._waiting: dict[str, deque[JobRecord]] = defaultdict(deque)
        self._running: dict[str, JobRecord] = {}
        self._workers: dict[str, asyncio.Task[None]] = {}
        self._listeners: dict[str, set[asyncio.Queue[Event]]] = defaultdict(set)
        self._owners: dict[str, int] = defaultdict(int)
        self._graces: set[asyncio.Task[None]] = set()
        app.runner.listen(self._tell)

    # Queues

    def position(self, device: str) -> int:
        """The place a new job would have: 0 runs at once."""
        return len(self._waiting[device]) + (device in self._running)

    def submit(self, jobs: list[JobRecord], *, queue: bool) -> None:
        """Takes jobs for one device. Without `queue`, a device that has something to do is busy."""
        device = jobs[0].device
        if not queue:
            self.check_free(device)
        self._waiting[device].extend(jobs)
        worker = self._workers.get(device)
        if worker is None or worker.done():
            # No `await` since the check above, so nobody has come between.
            self._running[device] = self._waiting[device][0]
            self._workers[device] = asyncio.create_task(self._work(device))

    def check_free(self, device: str) -> None:
        if position := self.position(device):
            raise Busy(position)

    async def _work(self, device: str) -> None:
        waiting = self._waiting[device]
        try:
            while waiting:
                job = waiting.popleft()
                self._running[device] = job
                if self.app.storage.job(job.id).state.terminal:
                    continue  # cancelled while it waited
                try:
                    await self.app.runner.run(job)
                except Exception:
                    log.exception("job %s failed", job.id)  # it has ended as a device error
        finally:
            self._running.pop(device, None)

    async def cancel(self, id: str, state: JobState = JobState.CANCELLED) -> JobRecord:
        """Stops a job, on the device too. One that has ended stays as it ended."""
        job = self.app.storage.job(id)
        if job.state.terminal:
            return job
        if not await self.app.runner.cancel(id, state):
            return self.app.runner.end(job, state, "cancelled while it waited")
        await self.ended(id)
        return self.app.storage.job(id)

    async def ended(self, id: str) -> None:
        async for _ in self.events(id, after=0):
            pass

    async def close(self) -> None:
        """Stops everything, and waits until the devices have let go."""
        for waiting in self._waiting.values():
            for job in waiting:
                if not self.app.storage.job(job.id).state.terminal:
                    self.app.runner.end(job, JobState.INTERRUPTED, "the service stopped")
            waiting.clear()
        for job in list(self._running.values()):
            with contextlib.suppress(Exception):
                await self.app.runner.cancel(job.id, JobState.INTERRUPTED)
        tasks = [*self._workers.values(), *self._graces]
        for grace in self._graces:
            grace.cancel()
        _, stuck = await asyncio.wait(tasks, timeout=10) if tasks else (set(), set())
        for task in stuck:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # Events

    def _tell(self, event: Event) -> None:
        for queue in self._listeners.get(event.job, ()):
            queue.put_nowait(event)

    def events(self, job: str, after: int = 0) -> AsyncGenerator[Event | None]:
        return self.events_of([job], after)

    async def events_of(self, jobs: Sequence[str], after: int = 0) -> AsyncGenerator[Event | None]:
        """The events of some jobs from the one after `after` until all have ended. `None` is a sign of
        life.

        They are read from the storage, where the runner puts them before it tells anyone. So nothing is
        missed, and a job that another process runs or has closed ends here as well.
        """
        told: asyncio.Queue[Event] = asyncio.Queue()
        last = dict.fromkeys(jobs, after)
        going = list(last)
        for job in last:
            self._listeners[job].add(told)
        try:
            while True:
                found: list[Event] = []
                for job in list(going):
                    record = self.app.storage.job(job)  # raises when there is no such job
                    new = [
                        Event(id, job, kind, json.loads(body))
                        for id, kind, body in self.app.storage.events(job, last[job])
                    ]
                    if new:
                        last[job] = new[-1].id
                    ended = any(_final(event) for event in new)
                    if record.state.terminal and not ended:
                        ended = True
                        if not self._told_its_end(job):
                            # The index was built anew, and events are in no file.
                            end = {"state": record.state.value, "detail": record.detail}
                            new.append(Event(last[job], job, "state_changed", end))
                    if ended:
                        going.remove(job)
                    found += new
                for event in sorted(found, key=lambda event: event.id):
                    yield event
                if not going:
                    return
                try:
                    await asyncio.wait_for(told.get(), KEEP_ALIVE)
                except TimeoutError:
                    yield None
        finally:
            for job in last:
                self._listeners[job].discard(told)
                if not self._listeners[job]:
                    self._listeners.pop(job, None)

    def _told_its_end(self, job: str) -> bool:
        stored = self.app.storage.events(job)
        return any(_final(Event(id, job, kind, json.loads(body))) for id, kind, body in stored)

    # Owners

    def own(self, job: str) -> None:
        self._owners[job] += 1

    def disown(self, job: str) -> None:
        """The owner's connection is gone. Unless one comes back in time, so is the job."""
        self._owners[job] -= 1
        if self._owners[job] <= 0:
            self._owners.pop(job, None)
            task = asyncio.create_task(self._grace(job))
            self._graces.add(task)
            task.add_done_callback(self._graces.discard)

    async def _grace(self, job: str) -> None:
        await asyncio.sleep(self.app.config.owner_grace_seconds)
        if job not in self._owners and not self.app.storage.job(job).state.terminal:
            log.info("the client of job %s is gone; cancelling", job)
            await self.cancel(job, JobState.CANCELLED_BY_CLIENT)


def _final(event: Event) -> bool:
    return event.kind == "state_changed" and JobState(event.data["state"]).terminal
