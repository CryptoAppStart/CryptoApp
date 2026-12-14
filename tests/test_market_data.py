"""Synthetic data only. No real provider, clock or deployment required."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from market_data.collector import Collector, Feed
from market_data.delta import Delta, RateLimited, stream, universe
from market_data.store import (
    DAY,
    FIVE_WINDOW,
    MINUTE_WINDOW,
    PAGE,
    Candle,
    Reader,
    Store,
    aggregate,
    boundary,
)

END = 20000 * DAY
SYMBOL = "TESTUSD"


def bar(t, v=1):
    base = 500 + t // 60 % 31
    return Candle(t, base, base + 3, base - 2, base + 1, v)


def history(start, end):
    return [bar(t) for t in range(start, end, 60)]


class FakeDelta:
    def __init__(self, symbols=(SYMBOL,), launch=0):
        self.markets = dict.fromkeys(symbols, launch)
        self.calls = []
        self.missing = set()

    def discover(self, requested):
        return self.markets.copy()

    def history(self, symbol, start, end):
        self.calls.append((symbol, start, end))
        return [b for b in history(start, end) if b.time not in self.missing]


class FakeFeed(Feed):
    def configure(self, symbols):
        self.symbols = tuple(symbols)


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.close())
        self.reader = Reader(self.path)
        self.addCleanup(self.reader.close)

    def read(self, step=60, start=END - 3600, end=END, **options):
        return self.reader.read(SYMBOL, step, start, end, **options)

    def test_wal_reader_readonly_and_isolation(self):
        self.assertEqual(self.store.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        with self.assertRaises(sqlite3.OperationalError):
            self.reader.db.execute("DELETE FROM candles")
        self.store.ingest("OTHER", [bar(END - 60)], END)
        self.assertEqual(self.read(), [])
        with self.assertRaises(ValueError):
            self.read(limit=2001)
        with self.assertRaises(ValueError):
            self.read(90)

    def test_in_progress_excluded_even_at_boundary(self):
        self.assertEqual(boundary(END + 4), END - 60)
        self.store.ingest(SYMBOL, history(END - 120, END + 120), boundary(END + 4))
        self.assertEqual(self.read(end=END + 120), [bar(END - 120)])
        self.assertEqual(boundary(END + 5), END)

    def test_gap_then_late_completion_and_replay(self):
        bars = history(END - 300, END)
        missing = bars.pop(2)
        self.store.ingest(SYMBOL, bars, END)
        self.assertEqual(self.read(300), [])
        self.assertTrue(list(self.store.windows(SYMBOL, END - 300, END)))
        self.store.ingest(SYMBOL, [missing], END)
        self.assertEqual(self.store.ingest(SYMBOL, bars * 2, END), 0)
        self.assertEqual(len(self.read()), 5)
        self.assertEqual(self.read(300)[0].volume, 5)
        self.assertEqual(list(self.store.windows(SYMBOL, END - 300, END)), [])

    def test_pending_rollover_rest_correction_and_no_regression(self):
        bars = history(END - 300, END)
        self.store.ingest(SYMBOL, bars, END, confirmed=False)
        self.assertEqual(self.read(300), [])
        self.assertEqual(self.read(300, confirmed_only=False)[0].volume, 5)
        self.store.ingest(SYMBOL, [bar(END - 60, 7)], END)
        self.assertEqual(self.read(300, confirmed_only=False)[0].volume, 11)
        self.assertEqual(self.read(300), [])
        self.assertTrue(list(self.store.windows(SYMBOL, END - 300, END)))
        corrected = bars[:-1] + [bar(END - 60, 9)]
        self.store.ingest(SYMBOL, corrected, END)
        self.store.ingest(SYMBOL, bars, END, confirmed=False)
        self.assertEqual(self.read(300, confirmed_only=True)[0].volume, 13)
        self.assertEqual(self.read(), corrected)

    def test_complete_utc_aggregation_ohlcv(self):
        rows = history(END - 3600, END)
        self.store.ingest(SYMBOL, rows[::-1], END)
        hour = Candle(
            END - 3600,
            rows[0].open,
            max(r.high for r in rows),
            min(r.low for r in rows),
            rows[-1].close,
            60,
        )
        self.assertEqual(self.read(3600), [hour])
        self.assertEqual(self.read(3600, start=END - 3599), [])
        self.assertEqual(self.read(3600, end=END - 1), [])
        self.assertEqual(len(self.read(900, limit=2)), 2)
        self.assertEqual(len(self.read(180)), 20)
        self.assertEqual(list(aggregate(rows[:5] + rows[6:], 60, 3600)), [])
        monday = 4 * DAY
        self.assertEqual(len(list(aggregate(history(monday, monday + 7 * DAY), 60, 7 * DAY))), 1)

    def test_atomic_rollback(self):
        self.store.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON candles
            WHEN NEW.step=300 BEGIN SELECT RAISE(ABORT,'synthetic'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.ingest(SYMBOL, history(END - 300, END), END)
        self.assertEqual(self.read(), [])

    def test_separate_retention_even_when_boundary_splits_bucket(self):
        start = END - MINUTE_WINDOW
        self.store.ingest(SYMBOL, history(start, start + 300), END + 60)
        self.assertEqual(len(self.read(60, start)), 4)
        self.assertEqual(len(self.read(300, start)), 1)
        old = END - FIVE_WINDOW
        self.store.ingest(SYMBOL, history(old - 300, old + 300), END)
        self.assertEqual(len(self.read(300, old - 300, start)), 1)
        self.assertEqual(self.read(60, old, start), [])
        self.assertEqual(self.store.prune(END + 120), 1)
        self.assertEqual(self.store.prune(END + 300), 4)
        self.assertEqual(self.read(300, old, start), [])

    def test_four_market_bootstrap_and_restart(self):
        fake = FakeDelta(universe())
        collector = Collector(self.store, universe(), fake, FakeFeed())
        now = END + 125
        for _ in range(80):
            collector.tick(now)
        self.assertTrue(all(0 < hi - lo <= PAGE for _, lo, hi in fake.calls))
        for s in universe():
            stats = self.store.stats(s, 0, END + 120)
            self.assertEqual(stats["60"]["rows"], 10080)
            self.assertEqual(stats["300"]["rows"], 4320)
            self.assertFalse(list(self.store.windows(s, 0, END + 120)))
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM candles").fetchone()[0], 57600)
        self.store.close()
        self.store = Store(self.path)
        fake.calls.clear()
        restarted = Collector(self.store, universe(), fake, FakeFeed())
        for _ in range(12):
            restarted.tick(now + 3600)
        self.assertEqual(len(fake.calls), 8)
        for s in universe():
            self.assertFalse(list(self.store.windows(s, 0, END + 3720)))
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM candles").fetchone()[0], 57600)

    def test_permanent_gap_then_repair(self):
        fake = FakeDelta(launch=END - 3600)
        fake.missing.add(END - 1200)
        collector = Collector(self.store, (SYMBOL,), fake, FakeFeed())
        for _ in range(8):
            collector.tick(END + 5)
        self.assertEqual(len(self.read()), 59)
        self.assertEqual(len(self.read(300)), 11)
        self.assertEqual(len(fake.calls), 2)
        fake.missing.clear()
        for _ in range(8):
            collector.tick(END + 905)
        self.assertEqual(len(self.read()), 60)
        self.assertEqual(len(self.read(300)), 12)

    def test_delisting_and_freshness(self):
        fake = FakeDelta(launch=END - 600)
        feed = FakeFeed()
        collector = Collector(self.store, (SYMBOL,), fake, feed)
        for _ in range(6):
            collector.tick(END + 5)
        feed.connected = True
        feed.update(SYMBOL, END * 1000000, bar(END), END)
        collector.report(END + 5)
        self.assertEqual(self.reader.health(END + 6)["status"], "ok")
        self.assertEqual(self.reader.health(END + 99)["status"], "stale")
        collector.report(END + 100)
        self.assertEqual(self.reader.health(END + 100)["status"], "degraded")
        fake.markets.clear()
        collector.tick(END + 906)
        self.assertEqual(feed.symbols, ())
        self.assertEqual(self.reader.health(END + 906)["inactive"], [SYMBOL])

    def test_no_permission_no_files(self):
        with tempfile.TemporaryDirectory() as state:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "market_data", "collect", "--state", state],
                env={"PATH": os.environ["PATH"]},
                check=False,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn(b"documented permission", result.stderr)
            self.assertEqual(list(Path(state).iterdir()), [])

    def test_reject_nonprivate_state_before_open(self):
        from market_data.__main__ import main

        with tempfile.TemporaryDirectory() as state:
            Path(state).chmod(0o755)
            with (
                patch.object(sys, "argv", ["market_data", "collect", "--state", state]),
                patch.dict(os.environ, {"DELTA_COLLECTION_AND_RETENTION_APPROVED": "yes"}),
                patch("sys.stderr"),
                patch("market_data.__main__.Collector") as mocked,
                self.assertRaises(SystemExit),
            ):
                main()
            mocked.assert_not_called()
            self.assertEqual(list(Path(state).iterdir()), [])

    def test_two_writers_excluded(self):
        import fcntl

        from market_data.__main__ import main

        with (
            tempfile.TemporaryDirectory() as state,
            (Path(state) / "collector.lock").open("a") as lock,
        ):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with (
                patch.object(sys, "argv", ["market_data", "collect", "--state", state]),
                patch.dict(os.environ, {"DELTA_COLLECTION_AND_RETENTION_APPROVED": "yes"}),
                patch("market_data.__main__.Collector") as mocked,
                self.assertRaises(BlockingIOError),
            ):
                main()
            mocked.assert_not_called()
            self.assertFalse((Path(state) / "candles.sqlite3").exists())

    def test_rest_cooldown_keeps_ws_and_maintenance_alive(self):
        fake = FakeDelta()
        feed = FakeFeed()
        collector = Collector(self.store, (SYMBOL,), fake, feed)
        collector.tick(END)
        with patch.object(fake, "history", side_effect=RateLimited(300)) as call:
            collector.tick(END + 5)
            feed.closed.append((SYMBOL, bar(END - 60)))
            collector.tick(END + 65)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(self.read(confirmed_only=False), [bar(END - 60)])
            self.assertEqual(self.reader.health(END + 65)["rest_errors"], 1)


class TransportTests(unittest.TestCase):
    def test_catalog_paging_filter_and_stalled_cursor(self):
        d = Delta()
        item = {
            "symbol": SYMBOL,
            "state": "live",
            "contract_type": "perpetual_futures",
            "trading_status": "operational",
            "notional_type": "vanilla",
            "launch_time": "2020-01-01T00:00:00Z",
        }
        page = {
            "meta": {"after": "abc"},
            "result": [
                dict(item, symbol="INACTIVE", state="expired"),
                dict(item, symbol="FUT", contract_type="futures"),
                dict(item, symbol="BAD", trading_status="halted"),
            ],
        }
        with patch.object(
            d, "get", side_effect=[page, {"result": [item, dict(item, symbol="OTHER")]}]
        ):
            self.assertEqual(d.discover([SYMBOL, "FUT", "BAD", "INACTIVE"]), {SYMBOL: 1577836800})
        with patch.object(d, "get", return_value=page), self.assertRaises(ValueError):
            d.discover([SYMBOL])

    def test_inclusive_api_end_reverse_order_and_duplicates(self):
        d = Delta()

        def row(t):
            return {"time": t, "open": "1", "high": 3, "low": 1, "close": 2, "volume": "2"}

        with patch.object(
            d, "get", return_value={"result": [row(120), row(60), row(60), row(0)]}
        ) as get:
            self.assertEqual([b.time for b in d.history(SYMBOL, 0, 120)], [0, 60])
            self.assertEqual(get.call_args.kwargs["end"], 119)
        conflict = {"result": [row(0), dict(row(0), close=1)]}
        with patch.object(d, "get", return_value=conflict), self.assertRaises(ValueError):
            d.history(SYMBOL, 0, 60)
        with self.assertRaises(ValueError):
            d.history(SYMBOL, 0, PAGE + 60)

    def test_bad_bars_and_universe(self):
        for v in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                bar(0, v)
        with self.assertRaises(ValueError):
            bar(1)
        with self.assertRaises(ValueError):
            Candle(60, 1, 2, 1, 3, 1)
        for val in ("a,b,c,d,e", "", "BTCUSD,BTCUSD", "MARK:BTCUSD", "AA,BB,CC,DD,EE"):
            with self.assertRaises(ValueError):
                universe(val)

    def test_429_header_is_milliseconds(self):
        error = HTTPError("https://test.invalid", 429, "", {"X-RATE-LIMIT-RESET": "43000"}, None)
        with patch("market_data.delta.urlopen", side_effect=error):
            with self.assertRaises(RateLimited) as caught:
                Delta().get("products")
            self.assertEqual(caught.exception.delay, 43)

    def test_compact_ws_and_rejection(self):
        ack = {
            "type": "subscriptions",
            "channels": [{"name": "candlestick_1m", "symbols": [SYMBOL]}],
        }
        msg = {
            "type": "candlestick_1m",
            "sy": SYMBOL,
            "res": "1m",
            "ts": 61000000,
            "cst": 60000000,
            "o": 1,
            "h": 2,
            "l": 1,
            "c": 2,
            "v": 3,
        }
        ws = MagicMock()
        with patch("market_data.delta.connect") as connect:
            connect.return_value.__enter__.return_value = ws
            ws.recv.side_effect = map(json.dumps, [ack, msg])
            with closing(stream([SYMBOL], Event())) as events:
                self.assertIsNone(next(events))
                self.assertEqual(next(events), (SYMBOL, 61000000, Candle(60, 1, 2, 1, 2, 3)))
            ack["channels"][0]["error"] = "bad"
            ws.recv.side_effect = [json.dumps(ack)]
            with self.assertRaises(ConnectionError):
                next(stream([SYMBOL], Event()))

    def test_ws_ordering_gap_and_bound(self):
        feed = Feed()
        feed.update(SYMBOL, 1, bar(0), 1)
        feed.update(SYMBOL, 1, bar(0, 99), 1)
        self.assertEqual(feed.drain(60), [])
        feed.update(SYMBOL, 60000000, bar(60), 60)
        self.assertEqual(feed.drain(0), [])
        self.assertEqual(feed.drain(60), [(SYMBOL, bar(0))])
        feed.update(SYMBOL, 180000000, bar(180), 180)
        self.assertFalse(feed.drain(180))
        for i in range(240, 6000, 60):
            feed.update(SYMBOL, i * 1000000, bar(i), i)
        self.assertEqual(len(feed.closed), 64)
        self.assertGreater(feed.dropped, 0)

    def test_silent_subscription_timeout_despite_heartbeats(self):
        ws = MagicMock()
        ack = {
            "type": "subscriptions",
            "channels": [{"name": "candlestick_1m", "symbols": [SYMBOL]}],
        }
        ws.recv.side_effect = map(json.dumps, [ack, {"type": "heartbeat"}])
        with (
            patch("market_data.delta.connect") as connect,
            patch("market_data.delta.time.monotonic", side_effect=[0, 1, 2, 3, 181, 182]),
        ):
            connect.return_value.__enter__.return_value = ws
            with closing(stream([SYMBOL], Event())) as events:
                self.assertIsNone(next(events))
                with self.assertRaisesRegex(TimeoutError, "silent"):
                    next(events)

    def test_feed_thread_restarts_after_failure(self):
        feed = Feed()
        feed.symbols = (SYMBOL,)

        def broken(symbols, stop):
            yield None
            yield SYMBOL, 1, bar(0)
            raise ConnectionError("fixture")

        with (
            patch("market_data.collector.stream", side_effect=broken) as transport,
            patch.object(feed.stop, "wait", side_effect=[False, False, True]),
        ):
            feed.run()
        self.assertEqual(transport.call_count, 2)
        self.assertEqual(feed.disconnects, 2)
        self.assertFalse(feed.connected)
        self.assertEqual(feed.forming, {})
