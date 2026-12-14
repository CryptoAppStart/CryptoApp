"""Offline checks for the three independent runtimes. Never start either worker."""

import ast
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from long_only import server
from long_only.store import Store as Portfolio
from market_data import __main__ as engine
from market_data.store import Candle
from market_data.store import Store as History

ROOT = Path(__file__).resolve().parents[1]


class RuntimeIsolationTests(unittest.TestCase):
    def test_collection_setting_cannot_start_portfolio(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "portfolio.sqlite3"
            args = ["long_only.server", "--database", str(path)]
            env = {"DELTA_COLLECTION_AND_RETENTION_APPROVED": "yes"}
            with (
                patch.dict(os.environ, env, clear=True),
                patch.object(sys, "argv", args),
                patch.object(server, "Store") as store,
                patch("sys.stderr"),
                self.assertRaises(SystemExit) as error,
            ):
                server.main()
            self.assertEqual(error.exception.code, 2)
            store.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_portfolio_setting_cannot_start_collector(self):
        with tempfile.TemporaryDirectory() as directory:
            args = ["market_data", "collect", "--state", directory]
            env = {"CRYPTOAPP_LONG_ONLY_ENABLED": "yes"}
            with (
                patch.dict(os.environ, env, clear=True),
                patch.object(sys, "argv", args),
                patch.object(engine, "Collector") as collector,
                patch("sys.stderr"),
                self.assertRaises(SystemExit) as error,
            ):
                engine.main()
            self.assertEqual(error.exception.code, 2)
            collector.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_incompatible_databases_rejected_without_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            candles = Path(folder) / "candles.sqlite3"
            portfolio = Path(folder) / "portfolio.sqlite3"
            with closing(History(candles)) as writer:
                writer.ingest("TEST", [Candle(60, 1, 2, 1, 2, 4)], 120)
            paper = Portfolio(portfolio)
            with closing(paper.db):
                paper.migrate()
                paper.put("fixture", {"ok": True})
            for path, wrong in [(portfolio, History), (candles, Portfolio)]:
                with self.subTest(path=path.name):
                    original = path.read_bytes()
                    with self.assertRaisesRegex(RuntimeError, "incompatible candle database"):
                        wrong(path)
                    self.assertEqual(path.read_bytes(), original)
                    with closing(sqlite3.connect(path)) as conn:
                        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_packages_have_no_cross_imports(self):
        for package, other in [("market_data", "long_only"), ("long_only", "market_data")]:
            for path in (ROOT / package).glob("*.py"):
                for node in ast.walk(ast.parse(path.read_text())):
                    if isinstance(node, ast.Import):
                        self.assertNotIn(other, [n.name.split(".")[0] for n in node.names])
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotEqual((node.module or "").split(".")[0], other)

    def test_independent_services_and_static_chart(self):
        deploy = ROOT / "deploy"
        chart = (deploy / "cryptoapp-chart.service").read_text()
        self.assertIn("-m http.server 8050 --bind 127.0.0.1 --directory web", chart)
        self.assertNotIn("long_only", chart)
        self.assertNotIn("market_data", chart)
        self.assertNotIn("/long-only/", (ROOT / "web/index.html").read_text())
        collector = (deploy / "cryptoapp-market-data.service").read_text()
        self.assertIn("StateDirectory=cryptoapp-market-data", collector)
        self.assertIn("ConditionPathExists=/etc/cryptoapp-market-data.env", collector)
        self.assertIn(" -m market_data collect", collector)
        self.assertNotIn("long_only", collector)
        self.assertNotIn("long-only", collector)
        self.assertNotIn("DELTA_COLLECTION_AND_RETENTION_APPROVED=yes", collector)
        updater = (deploy / "server-update.sh").read_text()
        self.assertNotIn("long_only.server", updater)
        self.assertNotIn("long_only/requirements", updater)
        self.assertNotIn("cryptoapp-market-data.service", updater)
        prepare = (deploy / "prepare-market-data.sh").read_text()
        self.assertNotIn("systemctl", prepare)
        self.assertNotIn("long_only/requirements", prepare)
