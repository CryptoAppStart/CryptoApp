"""Synthetic writer and service safeguards. No market connections or service activation."""
import os
import socket
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from market_data import operations as ops
from market_data.collector import Collector, Feed
from market_data.store import Store, Reader, Candle

END = 1800000000


class OperationsTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.state = Path(d.name)
        self.file = self.state / "candles.sqlite3"

    def test_private_state_rejects_symlink_hardlink_and_exposed_sidecars(self):
        self.assertTrue(ops.private_state(self.state))
        self.file.touch(mode=0o600)
        for name in ("collector.lock", "candles.sqlite3-wal", "candles.sqlite3-shm"):
            path = self.state / name
            path.symlink_to(self.file)
            self.assertFalse(ops.private_state(self.state))
            path.unlink()
            os.link(self.file, path)
            self.assertFalse(ops.private_state(self.state))
            path.unlink()
            path.touch()
            path.chmod(0o644)
            self.assertFalse(ops.private_state(self.state))
            path.unlink()

    def test_wal_warning_and_disk_cutoffs(self):
        wal = Path(str(self.file) + "-wal")
        with wal.open("wb") as f:
            f.truncate(ops.WAL_WARN + 1)
            self.assertTrue(ops.check_space(self.file)["wal_warning"])
            f.truncate(ops.WAL_STOP)
            with self.assertRaises(ops.StorageLimit):
                ops.check_space(self.file)
            f.truncate(0)
        with self.file.open("wb") as f:
            f.truncate(ops.STATE_STOP)
            with self.assertRaises(ops.StorageLimit):
                ops.check_space(self.file)

    def test_low_disk_stops_before_contact_or_writes(self):
        with closing(Store(self.file)) as store:
            c = Collector(store, ("TEST",))
            low = SimpleNamespace(free=ops.MIN_FREE - 1)
            with patch.object(ops.shutil, "disk_usage", return_value=low), \
                    patch.object(c.delta, "discover") as discover, \
                    patch.object(c.feed, "close") as close, self.assertRaises(ops.StorageLimit):
                c.run(Event())
            discover.assert_not_called()
            close.assert_called_once()
            self.assertEqual(store.db.total_changes, 0)

    def test_read_page_does_not_pin_checkpoints(self):
        with closing(Store(self.file)) as store, Reader(self.file) as reader:
            candles = [Candle(t, 1, 1, 1, 1, 0) for t in range(END - 3600, END, 60)]
            store.ingest("TEST", candles, END)
            self.assertEqual(len(reader.read("TEST", 60, END - 3600, END, 1)), 1)
            store.heartbeat({"heartbeat": END})
            self.assertEqual(ops.resources(store.db, self.file)["checkpoint_pending"], 0)
            reader.db.execute("BEGIN")
            reader.health(END)
            store.heartbeat({"heartbeat": END + 1})
            self.assertGreater(ops.resources(store.db, self.file)["checkpoint_pending"], 0)
            reader.db.rollback()
            self.assertEqual(ops.resources(store.db, self.file)["checkpoint_pending"], 0)
        with self.assertRaises(sqlite3.ProgrammingError):
            reader.db.execute("SELECT 1")

    def test_health_resource_alert_and_bounded_logging(self):
        with closing(Store(self.file)) as store, Reader(self.file) as r:
            c = Collector(store, ("TEST",))
            c.markets = {"TEST": END - 300}
            c.catalog_ok = c.last_rest = END
            c.feed.connected = True
            c.feed.update("TEST", END * 1000000, Candle(END, 1, 1, 1, 1, 0), END)
            store.ingest("TEST", [Candle(t, 1, 1, 1, 1, 0)
                                   for t in range(END - 300, END, 60)], END)
            with patch("market_data.collector.log") as log:
                c.report(END + 5)
                c.report(END + 35)
                self.assertEqual(log.call_count, 1)
                current = r.health(END + 35)
                self.assertEqual(current["status"], "ok")
                self.assertIn("cpu_seconds", current["resources"])
                self.assertEqual(current["heartbeat"], END + 35)
                for change in ({"wal_warning": True}, {"rss_bytes": ops.RSS_WARN}):
                    with patch("market_data.collector.resources",
                               return_value={**current["resources"], **change}):
                        c.report(END + 36)
                        self.assertEqual(r.health(END + 36)["status"], "degraded")
                self.assertEqual(log.call_count, 3)  # WAL warning raised, then cleared.
                self.assertEqual(r.health(END + 127)["status"], "stale")

    def test_watchdog_from_writer_progress_only(self):
        address = str(self.state / "notify")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock, \
                patch.dict(os.environ, NOTIFY_SOCKET=address), closing(Store(self.file)) as store:
            sock.bind(address)
            sock.settimeout(1)
            c = Collector(store, ("TEST",), feed=Feed())
            event = Event()
            with patch.object(c, "tick", side_effect=lambda now: event.set()):
                c.run(event)
            self.assertEqual(sock.recv(100), b"READY=1")
            self.assertEqual(sock.recv(100), b"WATCHDOG=1")
            with patch.object(c, "tick", side_effect=RuntimeError), self.assertRaises(RuntimeError):
                c.run(Event())
            self.assertEqual(sock.recv(100), b"READY=1")
            sock.setblocking(False)
            with self.assertRaises(BlockingIOError):
                sock.recv(100)
