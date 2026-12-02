import json
import tempfile
import unittest
from collections import Counter
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from long_only.delta import Delta
from long_only.portfolio import Portfolio
from long_only.research import simulate
from long_only.server import API, Handler
from long_only.store import Store, closed_positions, dump
from long_only.strategy import (CANDLE_SECONDS as STEP, DEFAULT_CONFIG, WARMUP, Candle, execution,
                                fees, indicator, size_entry)
from long_only.worker import Worker

T = 1_800_000_000


def product(symbol="BTCUSD", **fields):
    return {
        "symbol": symbol, "eligible": True, "multiplier": 1, "fx": 1, "lot": 1, "minimum": 1,
        "max_quantity": 100000, "initial": 0.005, "maintenance": 0.0025, "taker": 0.0005,
        "funding_interval": 0, "funding_anchor": 0, **fields,
    }


def bar(when, price, spread=0.1, volume=10000, op=None):
    op = price if op is None else op
    return Candle(when, op, max(price, op) + spread, min(price, op) - spread, price, volume)


class StrategyTests(unittest.TestCase):
    def test_fresh_crossover_and_stale_follow_through(self):
        prior = {"fast": 100, "slow": 100, "trend": 100, "atr": 1,
                 "close": 100, "count": WARMUP, "time": T - STEP}
        signal = indicator(prior, bar(T, 101))
        self.assertTrue(signal["signal"])
        self.assertFalse(indicator(signal, bar(T + STEP, 103))["signal"])

    def test_crossover_at_or_below_trend_is_ignored(self):
        prior = {"fast": 100, "slow": 100, "trend": 104, "atr": 1,
                 "close": 100, "count": WARMUP, "time": T - STEP}
        below = indicator(prior, bar(T, 101))
        self.assertGreater(below["fast"], below["slow"])
        self.assertFalse(below["signal"])
        self.assertFalse(indicator(below, bar(T + STEP, 108))["signal"])
        self.assertFalse(indicator(prior, bar(T, 104))["signal"])

    def test_gap_restarts_warmup(self):
        prior = {"fast": 100, "slow": 100, "trend": 100, "atr": 1,
                 "close": 100, "count": WARMUP, "time": T - 2 * STEP}
        self.assertEqual(indicator(prior, bar(T, 102))["count"], 1)

    def test_fee_gst_and_actual_size(self):
        self.assertEqual(fees(8000, 0.0005, 0.18), (4, 0.72))
        self.assertEqual(execution([(100, 1), (102, 2)], 2), 101)
        p, reason = size_entry(product(multiplier=0.01, fx=85, lot=2, minimum=2),
                               [(100, 35), (100.5, 200)], [(99.8, 300)], 1, 400, DEFAULT_CONFIG, 0.0003)
        self.assertIsNone(reason)
        self.assertEqual(p["quantity"] % 2, 0)
        self.assertLessEqual(p["notional"], 8000)
        self.assertEqual(p["leverage"], 20)
        self.assertGreater(p["entry_slippage"], 0)
        self.assertEqual(p["initial_stop"], p["entry_price"] - 2)
        self.assertLessEqual(p["planned_loss"], 400)

    def test_liquidation_leverage_minimum_and_cost_gates(self):
        args = ([(100, 100)], [(99.9, 100)])
        p, message = size_entry(product(), *args, 5, 400, DEFAULT_CONFIG, 0)
        self.assertIsNone(p)
        self.assertIn("liquidation", message)
        p, message = size_entry(product(initial=0.1), *args, 1, 400, DEFAULT_CONFIG, 0)
        self.assertIsNone(p)
        self.assertIn("leverage", message)
        p, message = size_entry(product(minimum=100), *args, 1, 400, DEFAULT_CONFIG, 0)
        self.assertIsNone(p)
        self.assertIn("minimum", message)
        p, message = size_entry(product(), [(100, 100)], [(92, 100)], 1, 400, DEFAULT_CONFIG, 0)
        self.assertIsNone(p)
        self.assertTrue("liquidation" in message or "costs" in message)

    def test_delta_funding_uses_only_closed_published_observation(self):
        class Fixture(Delta):
            def series(self, symbol, start, end, *args):
                if symbol.startswith("FUNDING:"):
                    return iter([{"time": T, "open": -0.01, "close": -0.01},
                                 {"time": T + STEP, "open": 1, "close": 2}])
                return iter([{"time": T, "open": 100}, {"time": T + STEP, "open": 101}])

        feed = Fixture()
        self.assertEqual(feed.funding_history("BTCUSD", [T], T + 5), {})
        self.assertEqual(feed.funding_history("BTCUSD", [T, T + STEP], T + 5 * STEP), {T: (-0.0001, 100)})


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "paper.sqlite3"
        self.store = Store(self.path)
        self.store.migrate()
        self.portfolio = Portfolio(self.store)
        with self.store.transaction():
            self.portfolio.initialize(T, status="running")

    def tearDown(self):
        self.store.db.close()
        self.folder.cleanup()

    def queue_signal(self, symbol, when=T, atr=1):
        session = self.portfolio.session()["id"]
        self.store.db.execute("INSERT OR IGNORE INTO signals VALUES (?,?,?,?,?)",
                              (session, symbol, when - STEP, "pending", dump({"atr": atr, "confirmed": when})))
        return self.store.db.execute("SELECT * FROM signals WHERE session=? AND symbol=? AND candle=?",
                                     (session, symbol, when - STEP)).fetchone()

    def open(self, symbol="AAA", when=T, atr=1, interval=0):
        signal = self.queue_signal(symbol, when, atr)
        return self.portfolio.enter(signal, product(symbol, funding_interval=interval),
                                    [(100, 100000)], [(99.9, 100000)], when, {}, when)

    def trade(self, symbol, exit_price, when):
        position = self.open(symbol, when)
        self.assertIsNotNone(position)
        return self.portfolio.close(position, [(exit_price, 100000)], when + 5, "atr_stop")

    def mark_ws(self, worker, price, when, symbol="AAA", bid=None):
        worker.events.put({"type": "mark_price", "symbol": "MARK:" + symbol, "timestamp": int(when * 1e6),
                           "price": price, "best_bid": price if bid is None else bid, "best_ask": price + 0.01,
                           "bid_qty": 100000, "ask_qty": 100000})

    def command(self, action, now):
        command_id = str(uuid4())
        with self.store.transaction():
            self.store.db.execute("INSERT INTO commands VALUES (?,?,?,?,?,?)",
                                  (command_id, self.portfolio.session()["id"], now, action, "pending", "{}"))
        return command_id

    def test_fixed_atr_upward_only_trailing_and_intrabar_close_while_paused(self):
        with self.store.transaction():
            p = self.open(atr=2)
            self.assertEqual((p["initial_stop"], p["distance"]), (96, 4))
            for index, price in enumerate([104, 108, 112, 105]):
                self.portfolio.ingest_candle("AAA", bar(T + index * STEP, price, 0.5), T + (index + 1) * STEP)
            p = self.portfolio.position("AAA")
            self.assertEqual(p["entry_atr"], 2)
            self.assertEqual([t["stop"] for t in p["trailing"]], [100, 104, 108])
            self.portfolio.set_status("pause", T + 4 * STEP)
        now = T + 4 * STEP + 3
        worker = Worker(self.store, Event(), clock=lambda: now)
        worker.connected = True
        self.mark_ws(worker, 107, now)
        worker.consume()
        worker.pool.shutdown()
        trade, = closed_positions(self.store, self.portfolio.session()["id"])
        self.assertEqual((trade["exited"], trade["exit_price"], trade["stop"], trade["reason"]), (now, 107, 108, "atr_stop"))
        self.assertEqual(self.portfolio.session()["status"], "paused")

    def test_stale_signal_duplicate_fill_and_no_more_than_ten_positions(self):
        with self.store.transaction():
            for i in range(10):
                self.assertIsNotNone(self.open(f"COIN{i}"))
            self.assertIsNone(self.open("EXTRA"))
            self.assertIsNone(self.open("COIN1"))
            stale = self.queue_signal("STALE", T + STEP)
            self.assertIsNone(self.portfolio.enter(stale, product(), [(100, 1000)], [(99, 1000)],
                                                   T + STEP, {}, T + STEP + 31))
            self.assertEqual(len(self.portfolio.positions()), 10)
            self.assertEqual(self.portfolio.summary()["used"], 4000)
            self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM signals WHERE status='filled'").fetchone()[0], 10)

    def test_portfolio_wide_doubling_profit_below_zero_and_positive_reset(self):
        with self.store.transaction():
            self.trade("AAA", 99, T)
            self.assertEqual((self.portfolio.session()["level"], self.portfolio.session()["losses"]), (0, 1))
            self.trade("BBB", 99, T + STEP)
            session = self.portfolio.session()
            self.assertEqual((session["level"], session["losses"]), (1, 0))
            partial = self.trade("CCC", 100.2, T + 2 * STEP)
            self.assertGreater(partial["net"], 0)
            self.assertLess(partial["cumulative_realized"], 0)
            self.assertEqual((partial["margin"], self.portfolio.session()["level"]), (800, 1))
            positive = self.trade("DDD", 102, T + 3 * STEP)
            self.assertGreater(positive["cumulative_realized"], 0)
            self.assertEqual((self.portfolio.session()["level"], self.portfolio.session()["losses"]), (0, 0))
            self.trade("EEE", 99, T + 4 * STEP)
            self.trade("FFF", 99, T + 5 * STEP)
            self.assertEqual(self.portfolio.session()["level"], 1)

    def test_breakeven_clears_streak_and_cap_limits_escalation(self):
        with self.store.transaction():
            self.store.put("config", {"max_level": 1})
            for i in range(6):
                self.trade(f"LOSS{i}", 99.5, T + i * STEP)
            session = self.portfolio.session()
            self.assertEqual((session["level"], session["losses"]), (1, 2))
            Portfolio.apply_trade(session, {"id": "even", "net": 0, "cap_at_exit": 1, "exited": T + 6 * STEP})
            self.assertEqual((session["level"], session["losses"]), (1, 0))

    def test_insufficient_reserves_and_drawdown(self):
        with self.store.transaction():
            self.portfolio.finish_restart(T)
            session = self.portfolio.session()
            session.update(starting_capital=400, peak=400)
            self.portfolio.save_session(session)
            self.assertIsNone(self.open())  # fees require a buffer above reserved margin
            session.update(starting_capital=100000, peak=100000, max_drawdown=0.3)
            self.portfolio.save_session(session)
            self.assertIsNone(self.open("OTHER", T + STEP))

    def test_stop_and_bearish_prices_do_not_close_above_atr(self):
        with self.store.transaction():
            p = self.open(atr=2)
            self.portfolio.set_status("stop", T + 1)
            for i in range(3):
                self.portfolio.ingest_candle("AAA", bar(T + i * STEP, 99 - i), T + (i + 1) * STEP)
            self.portfolio.mark(self.portfolio.position("AAA"), 97, T + 3 * STEP + 1)
            self.assertEqual(self.portfolio.position("AAA")["id"], p["id"])
            self.assertIsNone(self.portfolio.position("AAA")["exit_trigger"])
            self.assertIsNone(self.open("OTHER", T + 4 * STEP))

    def test_restart_waits_for_price_and_archives_pending_funding(self):
        due = T + STEP
        now = T + STEP + 20
        old_id = self.portfolio.session()["id"]
        with self.store.transaction():
            self.trade("LOSER1", 99, T)
            self.trade("LOSER2", 99, T + 10)
            position = self.open("AAA", T + 20, interval=STEP)
            self.assertEqual(position["entry_level"], 1)
        command_id = self.command("restart", now)
        worker = Worker(self.store, Event(), clock=lambda: now)
        worker.manage_commands()
        self.assertEqual(self.portfolio.session()["status"], "paused")
        self.assertIn("AAA", self.store.json_row("SELECT data FROM commands WHERE id=?", (command_id,))["message"])
        self.assertEqual(self.portfolio.position("AAA")["id"], position["id"])

        # Simulate loss of the process while the restart was waiting for a market price.
        worker.pool.shutdown()
        self.store.db.close()
        self.store = Store(self.path)
        self.portfolio = Portfolio(self.store)
        worker = Worker(self.store, Event(), clock=lambda: now + 1)
        worker.connected = True
        self.mark_ws(worker, 98.5, now + 1)
        worker.consume()
        worker.manage_commands()
        worker.manage_commands()
        worker.pool.shutdown()
        current = self.portfolio.session()
        self.assertNotEqual(current["id"], old_id)
        self.assertEqual((current["status"], current["starting_capital"], current["realized"], current["level"], current["losses"]),
                         ("running", 100000, 0, 0, 0))
        self.assertEqual(self.portfolio.positions(), [])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 2)
        archived = self.store.json_row("SELECT data FROM sessions WHERE id=?", (old_id,))
        self.assertTrue(archived["ended"])
        self.assertLess(archived["realized"], 0)
        self.assertTrue(self.portfolio.summary(archived)["provisional"])

        with self.store.transaction():
            self.assertEqual(self.portfolio.confirm_funding("AAA", due, -0.001, 99, "verified fixture", now + 600), 1)
            self.assertEqual(self.portfolio.confirm_funding("AAA", due, -0.001, 99, "verified fixture", now + 601), 0)
        adjusted = self.store.json_row("SELECT data FROM sessions WHERE id=?", (old_id,))
        self.assertGreater(adjusted["realized"], archived["realized"])
        self.assertFalse(self.portfolio.summary(adjusted)["provisional"])
        self.assertEqual(self.portfolio.session(), current)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM funding_adjustments").fetchone()[0], 1)
        self.assertEqual(len(closed_positions(self.store, old_id)), 3)

    def test_restart_with_profit_and_fresh_auto_resume(self):
        with self.store.transaction():
            trade = self.trade("AAA", 102, T)
            self.assertGreater(trade["net"], 0)
        self.command("restart", T + 30)
        worker = Worker(self.store, Event(), clock=lambda: T + 30)
        worker.manage_commands()
        worker.pool.shutdown()
        with self.store.transaction():
            self.assertIsNone(self.open("OLD", T))
            self.assertIsNotNone(self.open("NEW", T + STEP))
        self.assertEqual(self.portfolio.session()["realized"], 0)
        self.assertEqual(self.portfolio.summary()["used"], 400)

    def test_late_current_funding_replays_once_without_resizing_open_positions(self):
        with self.store.transaction():
            first = self.open("AAA", T, interval=STEP)
            self.portfolio.close(first, [(99, 1000)], T + STEP + 1, "atr_stop")
            self.trade("BBB", 99, T + 2 * STEP)
            other = self.open("CCC", T + 3 * STEP)
            self.assertEqual(other["margin"], 800)
            self.portfolio.confirm_funding("AAA", T + STEP, -0.02, 100, "verified fixture", T + 4 * STEP)
            session = self.portfolio.session()
            self.assertEqual(session["level"], 0)
            self.assertEqual(len(closed_positions(self.store, session["id"])), 2)
            self.assertEqual(self.portfolio.position("CCC")["quantity"], other["quantity"])
            self.assertEqual(self.portfolio.position("CCC")["margin"], 800)
            self.assertEqual(self.portfolio.position("CCC")["notional"], other["notional"])

    def test_stale_position_object_cannot_close_reopened_symbol(self):
        with self.store.transaction():
            first = self.open()
            first_trade = self.portfolio.close(first, [(98, 1000)], T + 10, "atr_stop")
            self.assertIsNotNone(first_trade)
            new = self.open(when=T + STEP)
            self.assertIsNone(self.portfolio.close(first, [(98, 1000)], T + STEP + 5, "restart"))
            self.assertEqual(self.portfolio.position("AAA")["id"], new["id"])

    def test_candle_boundary_stop_uses_first_crossing_even_if_mark_rebounds(self):
        with self.store.transaction():
            p = self.open(atr=2)
        boundary = T + STEP
        worker = Worker(self.store, Event(), clock=lambda: boundary + 1)
        worker.connected = True
        worker.recovered.add("AAA")
        worker.forming["AAA"] = (bar(T, 108), boundary - 0.5)
        self.mark_ws(worker, 103, boundary + 0.1)
        worker.events.put({"type": "candlestick_3m", "symbol": "AAA", "timestamp": int((boundary + 0.2) * 1e6),
                           "candle_start_time": boundary * 1_000_000, "open": 108, "high": 108,
                           "low": 107, "close": 107.5, "volume": 100})
        self.mark_ws(worker, 106, boundary + 0.3)
        worker.consume()
        worker.pool.shutdown()
        trade, = closed_positions(self.store, self.portfolio.session()["id"])
        self.assertEqual((trade["id"], trade["stop"], trade["exit_price"]), (p["id"], 104, 103))

    def test_unaffordable_doubling_leaves_existing_margin_unchanged(self):
        with self.store.transaction():
            self.portfolio.finish_restart(T)
            session = self.portfolio.session()
            session.update(starting_capital=600, peak=600)
            self.portfolio.save_session(session)
            self.trade("AAA", 99.9, T)
            self.trade("BBB", 99.9, T + STEP)
            self.assertEqual((self.portfolio.session()["level"], self.portfolio.session()["losses"]), (0, 2))
            new = self.open("CCC", T + 2 * STEP)
            self.assertEqual(new["margin"], 400)

    def test_persistence_and_websocket_recovery_use_next_live_quote(self):
        with self.store.transaction():
            p = self.open(atr=2)
            self.portfolio.ingest_candle("AAA", bar(T, 104), T + STEP)
            self.portfolio.set_status("pause", T + STEP)
        self.store.db.close()
        self.store = Store(self.path)
        self.portfolio = Portfolio(self.store)
        self.assertEqual(self.portfolio.position("AAA")["stop"], 100)
        self.assertEqual(self.portfolio.position("AAA")["entry_atr"], 2)
        self.assertEqual(self.portfolio.session()["status"], "paused")
        now = T + 2 * STEP + 10
        worker = Worker(self.store, Event(), clock=lambda: now)
        worker.connected = True
        worker.connection_started = now - 3
        worker.events.put({"type": "disconnected"})
        worker.consume()
        self.assertFalse(worker.connected)
        worker.events.put({"type": "connected"})
        worker.consume()
        self.assertTrue(worker.connected)
        worker.apply_history("AAA", ([bar(T + STEP, 105)], {T + STEP: 96.5}, True,
                                      p["id"], worker.connection_started), now)
        self.assertEqual(self.portfolio.position("AAA")["exit_trigger"]["reason"], "recovered_atr_stop")
        self.assertEqual(self.portfolio.position("AAA")["stop"], 100)
        self.mark_ws(worker, 103, now, bid=102.9)
        worker.consume()
        with self.store.transaction():
            worker.close_triggered(now)
        worker.pool.shutdown()
        trade, = closed_positions(self.store, self.portfolio.session()["id"])
        self.assertEqual((trade["exit_price"], trade["exited"]), (102.9, now))

    def test_simultaneous_stops_are_atomic_and_deterministic(self):
        with self.store.transaction():
            self.open("BBB")
            self.open("AAA")
        worker = Worker(self.store, Event(), clock=lambda: T + 5)
        worker.connected = True
        self.mark_ws(worker, 98, T + 5, "BBB")
        self.mark_ws(worker, 98, T + 5, "AAA")
        worker.consume()
        worker.pool.shutdown()
        trades = closed_positions(self.store, self.portfolio.session()["id"])
        self.assertEqual([t["symbol"] for t in trades], ["AAA", "BBB"])
        self.assertEqual(self.portfolio.session()["level"], 1)


class BacktestTests(unittest.TestCase):
    def test_three_minute_execution_gap_stop_and_isolated_portfolio(self):
        symbol = "BTCUSD"
        start = T + (WARMUP + 3) * STEP
        bars = [(symbol, bar(T + i * STEP, 100)) for i in range(WARMUP + 3)]
        bars.extend([(symbol, bar(start, 100.2)), (symbol, bar(start + STEP, 100.4, op=100.3)),
                     (symbol, bar(start + 2 * STEP, 101, op=100.5)), (symbol, bar(start + 3 * STEP, 99, op=99))])
        config = {**DEFAULT_CONFIG, "backtest_impact_bps": 0, "backtest_spread_bps": 0}
        report = simulate(bars, {symbol: product()}, {}, start, start + 4 * STEP, 100000, config)
        trade, = report["trades"]
        self.assertEqual(trade["entered"], start + STEP)
        self.assertEqual(trade["entry_price"], 100.3)
        self.assertEqual(trade["exit_price"], 99)
        self.assertEqual(trade["reason"], "atr_stop")
        self.assertGreaterEqual(len(trade["trailing"]), 1)
        self.assertEqual(report["coverage"][symbol], 4)

    def test_parallel_signals_share_position_slots_and_stable_order(self):
        symbols = [f"S{i:02}" for i in range(12)]
        start = T + (WARMUP + 1) * STEP
        prices = [100] * (WARMUP + 1) + [100.2, 100.3, 100.4]
        rows = [(symbol, bar(T + i * STEP, price, spread=0.01))
                for i, price in enumerate(prices) for symbol in reversed(symbols)]
        report = simulate(rows, {s: product(s) for s in symbols}, {}, start, start + 3 * STEP, 100000, DEFAULT_CONFIG)
        self.assertEqual([p["symbol"] for p in report["open_positions"]], symbols[:10])
        self.assertEqual(Counter(p["margin"] for p in report["open_positions"]), {400: 10})


class ApiTests(unittest.TestCase):
    def test_backend_controls_permissions_csv_and_existing_terminal(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "api.sqlite3"
            store = Store(database)
            store.migrate()
            portfolio = Portfolio(store)
            with store.transaction():
                session = portfolio.new_session(T)
            store.db.close()
            server = ThreadingHTTPServer(("127.0.0.1", 0), partial(
                Handler, db_path=database, origin="https://cryptoapp.test",
                operators={"operator@cryptoapp.test"}, directory="web"))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                payload = {"action": "restart", "id": str(uuid4()), "session": session["id"]}
                url = base + API + "/control"
                raw = json.dumps(payload).encode()
                with self.assertRaises(HTTPError) as denied:
                    urlopen(Request(url, raw, {"Content-Type": "application/json"}))
                self.assertEqual(denied.exception.code, 403)
                headers = {"Content-Type": "application/json", "Host": "cryptoapp.test",
                           "Origin": "https://cryptoapp.test", "Tailscale-User-Login": "operator@cryptoapp.test"}
                with urlopen(Request(url, raw, headers)) as accepted:
                    self.assertEqual(accepted.status, 202)
                with urlopen(Request(url, raw, headers)) as retry:
                    self.assertEqual(json.load(retry)["id"], payload["id"])
                with urlopen(base + API + "/sessions/current/trades.csv") as csv:
                    self.assertIn(b"entry_atr,distance,initial_stop,trailing", csv.read())
                with urlopen(base + "/") as page:
                    original = page.read()
                    self.assertIn(b'id="chart"', original)
                    self.assertIn(b'Long Only Algo Trading', original)
                with urlopen(base + "/long-only/") as page:
                    self.assertIn(b'Confirm Restart', page.read())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
