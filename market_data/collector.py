"""One bounded feed thread. One SQLite writer and serialized REST scheduler."""

import json
import logging
import time
from collections import deque
from contextlib import closing
from http.client import HTTPException
from threading import Event, Lock, Thread

from websockets.exceptions import InvalidStatus

from .delta import Delta, RateLimited, stream
from .operations import RSS_WARN, check_space, notify, resources
from .store import FIVE_WINDOW, boundary, ceil_to

LOG = logging.getLogger(__name__)


def log(event, **fields):
    LOG.info(json.dumps(dict(event=event, time=int(time.time()), **fields), allow_nan=False))


class Feed:
    """Keep only current snapshots and a short rollover buffer during REST I/O."""

    def __init__(self):
        self.lock = Lock()
        self.stop = Event()
        self.thread = None
        self.symbols = ()
        self.forming = {}
        self.closed = deque(maxlen=64)
        self.connected = False
        self.retry_at = 0
        self.disconnects = self.dropped = self.received = 0

    def configure(self, symbols):
        symbols = tuple(sorted(symbols))
        if symbols == self.symbols:
            return
        self.close()
        self.symbols = symbols
        with self.lock:
            self.closed.clear()
            self.forming.clear()
        if symbols:
            self.stop.clear()
            self.thread = Thread(target=self.run, name="delta-feed", daemon=True)
            self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(12)
            if self.thread.is_alive():
                raise RuntimeError("feed did not stop")
            self.thread = None

    def update(self, symbol, stamp, bar, now):
        with self.lock:
            previous = self.forming.get(symbol)
            if stamp > (now + 5) * 1_000_000 or (previous and stamp <= previous[0]):
                return
            if previous and bar.time == previous[1].time + 60:
                if len(self.closed) == self.closed.maxlen:
                    self.dropped += 1
                self.closed.append((symbol, previous[1]))
            self.forming[symbol] = stamp, bar
            self.received += 1

    def run(self):
        delay = 5
        while not self.stop.wait(max(0, self.retry_at - time.monotonic())):
            self.retry_at = time.monotonic() + 5
            try:
                with closing(stream(self.symbols, self.stop)) as events:
                    for event in events:
                        if event is None:
                            with self.lock:
                                self.connected = True
                        else:
                            self.update(*event, time.time())
                            delay = 5
            except Exception as exc:  # noqa: BLE001 - isolate all transport failures from the writer
                if isinstance(exc, RateLimited) or (
                    isinstance(exc, InvalidStatus) and exc.response.status_code == 429
                ):
                    delay = 300
                log("ws_error", error=type(exc).__name__, retry_s=delay)
            finally:
                with self.lock:
                    self.connected = False
                    self.forming.clear()
                    if not self.stop.is_set():
                        self.disconnects += 1
            self.retry_at = max(self.retry_at, time.monotonic() + delay)
            delay = min(60, delay * 2)

    def drain(self, end):
        with self.lock:
            ready = [(s, b) for s, b in self.closed if b.time < end]
            self.closed = deque(((s, b) for s, b in self.closed if b.time >= end), maxlen=64)
            return ready

    def metrics(self, now):
        with self.lock:
            return {
                "connected": self.connected,
                "disconnects": self.disconnects,
                "dropped": self.dropped,
                "received": self.received,
                "age_s": {
                    s: int(now - stamp / 1_000_000) for s, (stamp, _) in self.forming.items()
                },
            }


class Collector:
    def __init__(self, store, requested, delta=None, feed=None):
        self.store = store
        self.requested = requested
        self.delta = delta or Delta()
        self.feed = feed or Feed()
        self.markets = {}
        self.sweep = deque()
        self.recent = {}
        self.last_rest = 0
        self.rest_errors = self.rest_pages = self.writes = self.removed = 0
        self.catalog_at = self.catalog_ok = self.sweep_at = self.report_at = 0
        self.blocked_until = self.last_cleanup = self.disconnects = 0
        self.delay = 2
        self.logged_health = None
        self.log_at = 0

    def schedule(self, now, end):
        if now >= self.catalog_at:
            self.catalog_at = now + 30
            markets = self.delta.discover(self.requested)
            if markets != self.markets:
                self.feed.configure(markets)
                self.markets = markets
                self.recent.clear()
                self.sweep.clear()
                self.sweep_at = 0
                log("universe", active=sorted(markets))
            self.catalog_at = now + 900
            self.catalog_ok = now
            return
        if not self.markets:
            return
        # Refresh the newest three minutes first, even after a quiet or broken feed.
        for symbol, launch in self.markets.items():
            if self.recent.get(symbol, 0) < end:
                self.recent[symbol] = end
                self.fetch(symbol, max(end - 180, ceil_to(launch, 60)), end, end)
                return
        if not self.sweep and now >= self.sweep_at:
            for symbol, launch in self.markets.items():
                self.sweep.extend(
                    (symbol, left, right) for left, right in self.store.windows(symbol, launch, end)
                )
            self.sweep_at = now + 900
            log("repair_scan", pages=len(self.sweep))
        if self.sweep:
            symbol, left, right = self.sweep.popleft()
            self.fetch(symbol, max(left, end // 300 * 300 - FIVE_WINDOW), right, end)

    def fetch(self, symbol, left, right, end):
        if right <= left:
            return
        bars = self.delta.history(symbol, left, right)
        self.rest_pages += 1
        self.last_rest = end
        self.writes += self.store.ingest(symbol, bars, end)
        if len(bars) * 60 < right - left:
            log("sparse_history", symbol=symbol, start=left, end=right, rows=len(bars))

    def tick(self, now):
        check_space(self.store.path)
        end = boundary(now)
        if self.last_cleanup != end:
            self.removed += self.store.prune(end)
            self.last_cleanup = end
        for symbol, bar in self.feed.drain(end):
            self.writes += self.store.ingest(symbol, [bar], end, confirmed=False)
        if self.feed.disconnects != self.disconnects:
            self.disconnects = self.feed.disconnects
            self.sweep_at = 0
        if now >= self.blocked_until:
            try:
                self.schedule(now, end)
                self.delay = 2
            except (
                OSError,
                HTTPException,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                RateLimited,
                OverflowError,
            ) as exc:
                wait = exc.delay if isinstance(exc, RateLimited) else self.delay
                self.blocked_until = now + wait
                self.rest_errors += 1
                self.delay = min(120, self.delay * 2)
                self.sweep_at = min(self.sweep_at, now + 60)
                log("rest_error", error=type(exc).__name__, retry_s=wait)
        if now >= self.report_at:
            self.report(now)
            self.report_at = now + 30

    def report(self, now, stopped=False):
        end = boundary(now)
        ws = self.feed.metrics(now)
        stats = {s: self.store.stats(s, launch, end) for s, launch in self.markets.items()}
        usage = resources(self.store.db, self.store.path)
        healthy = (
            not usage["wal_warning"]
            and usage["rss_bytes"] < RSS_WARN
            and len(stats) == len(self.requested)
            and ws["connected"]
            and all(-5 <= ws["age_s"].get(s, 999) < 90 for s in stats)
            and 0 <= now - self.catalog_ok < 1800
            and self.blocked_until <= now
            and 0 <= now - self.last_rest < 120
            and all(
                not (m["missing"] or m["pending"]) and m["lag_s"] == 0
                for market in stats.values()
                for m in market.values()
            )
        )
        state = {
            "status": "stopped" if stopped else "ok" if healthy else "degraded",
            "heartbeat": int(now),
            "resources": usage,
            "ws": ws,
            "markets": stats,
            "inactive": sorted(set(self.requested) - set(stats)),
            "last_rest_boundary": self.last_rest,
            "rest_errors": self.rest_errors,
            "rest_pages": self.rest_pages,
            "changes": self.writes,
            "pruned": self.removed,
            "queued_pages": len(self.sweep),
            "catalog_at": self.catalog_ok,
        }
        self.store.heartbeat(state)
        # SQLite stays current every 30s. Journal only transitions and five-minute summaries.
        signature = (state["status"], usage["wal_warning"], ws["connected"])
        if signature != self.logged_health or now >= self.log_at:
            log("health", **state)
            self.logged_health, self.log_at = signature, now + 300

    def run(self, stop):
        next_ping = 0
        try:
            notify("READY=1")
            while not stop.is_set():
                self.tick(int(time.time()))
                if time.monotonic() >= next_ping:
                    notify("WATCHDOG=1")
                    next_ping = time.monotonic() + 15
                stop.wait(0.4 if self.sweep else 1)
        finally:
            self.feed.close()
        # Do not write another heartbeat after a storage failure.
        self.report(int(time.time()), stopped=True)
