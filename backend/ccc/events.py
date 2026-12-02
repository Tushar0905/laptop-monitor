"""In-process pub/sub for SSE. Thread-safe publish; subscribers are asyncio queues or plain queues."""
from __future__ import annotations
import asyncio, queue, threading


class Subscription:
    def __init__(self, loop=None):
        self.loop = loop
        self.q = asyncio.Queue(maxsize=1000) if loop else queue.Queue(maxsize=1000)

    def _put(self, item):
        try: self.q.put_nowait(item)
        except (asyncio.QueueFull, queue.Full): pass

    def push(self, item):
        if self.loop is not None:
            try: self.loop.call_soon_threadsafe(self._put, item)
            except RuntimeError: pass
        else:
            self._put(item)


class Bus:
    def __init__(self):
        self._subs: set[Subscription] = set()
        self._lock = threading.Lock()

    def subscribe(self, loop=None) -> Subscription:
        s = Subscription(loop)
        with self._lock: self._subs.add(s)
        return s

    def unsubscribe(self, s: Subscription):
        with self._lock: self._subs.discard(s)

    def count(self) -> int:
        with self._lock: return len(self._subs)

    def publish(self, event: str, data: dict | None = None):
        with self._lock: subs = list(self._subs)
        for s in subs: s.push((event, data or {}))
