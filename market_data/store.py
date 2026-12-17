"""Single-writer WAL database and bounded read-only candle queries (Unix seconds)."""

import json
import math
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import astuple, dataclass
from itertools import groupby
from pathlib import Path

DAY = 86400
MINUTE_WINDOW = 7 * DAY
FIVE_WINDOW = 15 * DAY
PAGE = 1500 * 60
GRACE = 5


def boundary(now):
    return (int(now) - GRACE) // 60 * 60


def ceil_to(t, step):
    return -(-t // step) * step


@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float

    def __post_init__(self):
        if (
            type(self.time) is not int
            or self.time < 0
            or self.time % 60
            or not all(
                math.isfinite(n) for n in (self.open, self.high, self.low, self.close, self.volume)
            )
            or not 0
            < self.low
            <= min(self.open, self.close)
            <= max(self.open, self.close)
            <= self.high
            or self.volume < 0
        ):
            raise ValueError("invalid candle")


def aggregate(rows: Iterable[Candle], step: int, period: int):
    """Input is sorted and unique. Only complete, aligned intervals are emitted."""
    if period < step or period % step:
        raise ValueError("period must be a multiple of source step")
    # Use Monday 00:00 UTC for ISO weeks. Other buckets align with the Unix epoch.
    anchor = 4 * DAY if period == 7 * DAY else 0

    def start(row):
        return (row.time - anchor) // period * period + anchor

    for t, group in groupby(rows, start):
        high, low, volume = 0, math.inf, 0.0
        expected = t
        for bar in group:
            if bar.time != expected:
                break
            if expected == t:
                opening = bar.open
            high, low = max(high, bar.high), min(low, bar.low)
            volume += bar.volume
            expected += step
        else:
            if expected == t + period:
                yield Candle(t, opening, high, low, bar.close, volume)


BAR_RANGE = " FROM candles WHERE symbol=? AND step=? AND t>=? AND t<?"
READ_BARS = "SELECT t, o, h, l, c, v" + BAR_RANGE
READ_PAGE = "SELECT t, o, h, l, c, v, confirmed" + BAR_RANGE
SCHEMA = """
CREATE TABLE IF NOT EXISTS candles(
    symbol TEXT NOT NULL, step INTEGER NOT NULL CHECK(step IN (60,300)),
    t INTEGER NOT NULL CHECK(t % step = 0),
    o REAL NOT NULL, h REAL NOT NULL, l REAL NOT NULL, c REAL NOT NULL,
    v REAL NOT NULL, confirmed INTEGER NOT NULL CHECK(confirmed IN (0,1)),
    PRIMARY KEY(symbol,step,t)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS health(id INTEGER PRIMARY KEY CHECK(id=1), snapshot TEXT NOT NULL);
PRAGMA user_version=1;
"""
INSERT = """INSERT INTO candles VALUES (?,?,?,?,?,?,?,?,?)
ON CONFLICT(symbol,step,t) DO UPDATE SET
 o=excluded.o,h=excluded.h,l=excluded.l,c=excluded.c,v=excluded.v,confirmed=excluded.confirmed
WHERE (excluded.confirmed=1 OR (candles.step=300 AND candles.confirmed=0)) AND
 (o,h,l,c,v,confirmed) != (excluded.o,excluded.h,excluded.l,excluded.c,excluded.v,excluded.confirmed)"""


class Reader:
    def __init__(self, path):
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3, isolation_level=None)
        self.db.execute("PRAGMA query_only=ON")

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def read(self, symbol, seconds, start, end, limit=1000, *, confirmed_only=True):
        """First limit bars wholly inside [start,end), in ascending order."""
        if not (
            type(seconds) is int
            and 60 <= seconds <= 7 * DAY
            and seconds % 60 == 0
            and type(limit) is int
            and 1 <= limit <= 2000
            and start < end
        ):
            raise ValueError("invalid interval or page size")
        step = 300 if seconds % 300 == 0 else 60
        sql = READ_BARS + (" AND confirmed=1" if confirmed_only else "") + " ORDER BY t"
        # Finalize the statement even on early page exits and decoding errors.
        with closing(self.db.execute(sql, (symbol, step, start, end))) as cursor:
            result = []
            for bar in aggregate((Candle(*row) for row in cursor), step, seconds):
                if bar.time + seconds <= end:
                    result.append(bar)
                    if len(result) == limit:
                        break
        return result

    def health(self, now):
        with closing(self.db.execute("SELECT snapshot FROM health")) as cursor:
            row = cursor.fetchone()
        state = json.loads(row[0]) if row else {}
        if not 0 <= now - state.get("heartbeat", -1000) <= 90:
            state["status"] = "stale"
        return state


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.db = sqlite3.connect(path, timeout=5)
        # Both applications used user_version=1. Check identity before any schema writes.
        columns = tuple(row[1] for row in self.db.execute("PRAGMA table_info(candles)"))
        if columns and columns != ("symbol", "step", "t", "o", "h", "l", "c", "v", "confirmed"):
            self.db.close()
            raise RuntimeError("incompatible candle database")
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            self.db.close()
            raise RuntimeError("unsupported database version")
        if self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            self.db.close()
            raise RuntimeError("WAL requires local writable storage")
        self.db.executescript(
            """
        PRAGMA synchronous=FULL;
        PRAGMA cache_size=-2048;
        PRAGMA wal_autocheckpoint=256;
        PRAGMA journal_size_limit=2097152;
        """
            + SCHEMA
        )

    def close(self):
        self.db.close()

    def ingest(self, symbol, bars, end, *, confirmed=True):
        """One UTC-aligned page or rollovers. Older minutes never enter SQLite."""
        if end % 60:
            raise ValueError("unaligned watermark")
        oldest = end // 300 * 300 - FIVE_WINDOW
        minutes = {bar.time: bar for bar in bars if oldest <= bar.time < end}
        if not minutes:
            return 0
        left = min(minutes) // 300 * 300
        right = min(end, max(minutes) // 300 * 300 + 300)
        if right - left > PAGE + 600:
            raise ValueError("split into smaller pages")
        cutoff = end - MINUTE_WINDOW
        before = self.db.total_changes
        with self.db:
            self.db.executemany(
                INSERT,
                (
                    (symbol, 60, *astuple(b), int(confirmed))
                    for b in minutes.values()
                    if b.time >= cutoff
                ),
            )
            # Merge page edges with durable minutes. REST supersedes WS after rollover.
            pending = set()
            for row in self.db.execute(READ_PAGE, (symbol, 60, max(left, cutoff), right)):
                minutes[row[0]] = Candle(*row[:6])
                if not row[6]:
                    pending.add(row[0] // 300 * 300)
            complete = aggregate((minutes[t] for t in sorted(minutes)), 60, 300)
            self.db.executemany(
                INSERT, ((symbol, 300, *astuple(b), int(b.time not in pending)) for b in complete)
            )
        return self.db.total_changes - before

    def prune(self, end):
        with self.db:
            return self.db.execute(
                "DELETE FROM candles WHERE (step=60 AND t<?) OR (step=300 AND t<?)",
                (end - MINUTE_WINDOW, end // 300 * 300 - FIVE_WINDOW),
            ).rowcount

    def windows(self, symbol, launch, end):
        """Yield missing or unconfirmed spans, newest first. Include oldest retained 5m bucket."""
        floor = max(ceil_to(launch, 60), end // 300 * 300 - FIVE_WINDOW)
        right = end
        while right > floor:
            left = max(floor, (right - 1) // PAGE * PAGE)
            missing = False
            for step in (60, 300):
                lo = ceil_to(max(left, end - MINUTE_WINDOW if step == 60 else floor), step)
                hi = right // step * step
                if hi <= lo:
                    continue
                count = self.db.execute(
                    "SELECT COUNT(*) FROM candles WHERE symbol=? AND step=? AND t>=? AND t<? AND confirmed=1",
                    (symbol, step, lo, hi),
                ).fetchone()[0]
                if count < (hi - lo) // step:
                    missing = True
            if missing:
                yield left, right
            right = left

    def stats(self, symbol, launch, end):
        report = {}
        for step, window in ((60, MINUTE_WINDOW), (300, FIVE_WINDOW)):
            hi = end // step * step
            lo = max(ceil_to(launch, step), hi - window)
            count, last, pending = self.db.execute(
                "SELECT COUNT(*),MAX(t),SUM(1-confirmed) FROM candles WHERE symbol=? AND step=? AND t>=? AND t<?",
                (symbol, step, lo, hi),
            ).fetchone()
            report[str(step)] = {
                "rows": count,
                "missing": max(0, (hi - lo) // step - count),
                "pending": pending or 0,
                "lag_s": None if last is None else hi - last - step,
            }
        return report

    def heartbeat(self, data):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO health VALUES(1,?)",
                (json.dumps(data, allow_nan=False, separators=(",", ":")),),
            )
