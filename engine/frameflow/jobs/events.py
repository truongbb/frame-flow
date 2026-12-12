from __future__ import annotations

import asyncio
import threading

from frameflow.domain.job import JobEvent, JobEventDraft
from frameflow.domain.time import Clock, format_utc
from frameflow.errors import SubscriptionClosed


class EventSubscription:
    def __init__(self, publisher: EventPublisher, maxsize: int) -> None:
        self._publisher = publisher
        self._queue: asyncio.Queue[JobEvent | None] = asyncio.Queue(maxsize=maxsize)
        self._closed = False
        self.overflowed = False

    def _deliver(self, event: JobEvent) -> None:
        if self._closed:
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self.overflowed = True
            self.close()

    async def get(self) -> JobEvent:
        if self._closed:
            raise SubscriptionClosed()
        value = await self._queue.get()
        if self._closed or value is None:
            raise SubscriptionClosed()
        return value

    def _wake(self) -> None:
        while not self._queue.empty():
            self._queue.get_nowait()
        self._queue.put_nowait(None)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._publisher._unsubscribe(self)
        loop = self._publisher._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._wake)
        else:
            self._wake()


class EventPublisher:
    def __init__(self, clock: Clock, *, record: bool = False):
        self.clock = clock
        self.record = record
        self.published: list[JobEvent] = []
        self._lock = threading.RLock()
        self._sequence = 0
        self._subscribers: list[EventSubscription] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def last_sequence(self) -> int:
        with self._lock:
            return self._sequence

    def subscribe(self, maxsize: int = 1000) -> EventSubscription:
        if maxsize <= 0:
            raise ValueError("Positive maxsize required")
        sub = EventSubscription(self, maxsize)
        with self._lock:
            self._subscribers.append(sub)
        return sub

    def _unsubscribe(self, sub: EventSubscription) -> None:
        with self._lock:
            if sub in self._subscribers:
                self._subscribers.remove(sub)

    def publish(self, draft: JobEventDraft, *, batch_revision: int | None) -> JobEvent:
        with self._lock:
            self._sequence += 1
            event = JobEvent(
                **draft.model_dump(),
                sequence=self._sequence,
                batch_revision=batch_revision,
                created_at=format_utc(self.clock.now()),
            )
            if self.record:
                self.published.append(event)
            for sub in tuple(self._subscribers):
                if self._loop and self._loop.is_running():
                    self._loop.call_soon_threadsafe(sub._deliver, event)
                else:
                    sub._deliver(event)
            return event
