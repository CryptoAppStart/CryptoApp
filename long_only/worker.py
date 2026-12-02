"""Single-writer live strategy driven by the shared market stream."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from queue import Empty, Full, Queue
from threading import Event, Thread

from .delta import Delta, number, timestamp
from .portfolio import Portfolio
from .store import Store, dump, load
from .strategy import CANDLE_SECONDS, WARMUP, Candle, execution

LOG = logging.getLogger(__name__)
QUOTE_MAX_AGE = 8
CLOSE_GRACE = 3


class Worker:
    def __init__(self, store, stop, delta=None, clock=time.time):
        self.store = store
        self.portfolio = Portfolio(store)
        self.stop = stop
        self.delta = delta or Delta()
        self.clock = clock
        self.events = Queue(maxsize=20_000)
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="delta-rest")
        self.markets = {}
        self.markets_active = set()
        self.quotes = {}
        self.depth_cache = {}
        self.forming = {}
        self.funding = {}
        self.last_candle = {}
        self.last_socket = 0
        self.last_market = 0
        self.connected = False
        self.connection_started = 0
        self.stream_stop = None
        self.stream_thread = None
        self.jobs = {}
        self.recovered = set()
        self.recovery_unverified = set()
        self.recovery_positions = {}
        self.candle_checks = {}
        self.funding_checks = {}
        self.next_funding_poll = 0
        self.catalog_check = 0
        self.health_check = 0
        self.started = self.clock()

    def publish(self, event):
        self.events.put(event, timeout=3)

    def read_socket(self, symbols, stop):
        while not stop.is_set() and not self.stop.is_set():
            try:
                with closing(self.delta.stream(symbols)) as stream:
                    for event in stream:
                        if stop.is_set() or self.stop.is_set():
                            return
                        self.publish(event)
            except Exception as exc:
                LOG.warning("websocket_disconnected", extra={"detail": type(exc).__name__})
            if not self.stop.is_set():
                try:
                    self.publish({"type": "disconnected"})
                except Full:
                    pass
            stop.wait(3)

    def start_stream(self, symbols):
        if self.stream_thread is not None:
            self.stream_stop.set()
            if self.stream_thread.is_alive():
                return
        self.stream_stop = Event()
        self.markets_active = set(symbols)
        self.stream_thread = Thread(target=self.read_socket, args=(sorted(symbols), self.stream_stop),
                                    name="delta-websocket", daemon=True)
        self.stream_thread.start()

    def run(self):
        with self.store.transaction():
            self.portfolio.initialize(self.started)
            self.store.put("health", {"started": self.started, "connected": False, "recovering": True})
        try:
            while not self.stop.is_set():
                self.collect()
                self.manage_commands()
                self.schedule()
                self.consume()
                self.fill_signals()
                self.checkpoint()
        finally:
            if self.stream_stop:
                self.stream_stop.set()
            self.pool.shutdown(wait=False, cancel_futures=True)
            with self.store.transaction():
                health = self.store.setting("health", {})
                self.store.put("health", {**health, "connected": False, "recovering": True})

    def submit(self, key, call, *args):
        if key not in self.jobs:
            self.jobs[key] = self.pool.submit(call, *args)

    def schedule(self):
        now = self.clock()
        if now >= self.catalog_check:
            self.submit(("catalog", ""), self.delta.markets)
            self.catalog_check = now + (900 if self.markets else 15)
        self.schedule_funding(now)
        if not self.markets:
            return
        positions = {p["symbol"]: p for p in self.portfolio.positions()}
        self.recovery_positions = {s: p for s, p in self.recovery_positions.items() if s in positions}
        targets = set(positions) | {symbol for symbol, p in self.markets.items() if p["eligible"]}
        if targets != self.markets_active and targets:
            self.start_stream(targets)
        if not self.connected:
            return
        boundary = int(now - CLOSE_GRACE) // CANDLE_SECONDS * CANDLE_SECONDS
        capacity = max(0, 24 - len(self.jobs))
        ordered = sorted(targets, key=lambda s: (s not in positions, self.candle_checks.get(s, 0), s))
        for symbol in ordered:
            if not capacity:
                break
            key = ("history", symbol)
            if key in self.jobs or self.candle_checks.get(symbol, 0) > now:
                continue
            last = self.last_candle.get(symbol)
            if last is None:
                row = self.store.json_row("SELECT data FROM scanner WHERE symbol=?", (symbol,))
                last = row["time"] if row else 0
                self.last_candle[symbol] = last
            if symbol in self.recovered and last >= boundary - CANDLE_SECONDS:
                self.candle_checks[symbol] = boundary + CANDLE_SECONDS + CLOSE_GRACE
                continue
            position = self.recovery_positions.get(symbol) if symbol not in self.recovered else None
            start = last + CANDLE_SECONDS if last else max(0, boundary - (WARMUP + 10) * CANDLE_SECONDS)
            if last and not position:
                start = max(start, boundary - (WARMUP + 10) * CANDLE_SECONDS)
            context = self.connection_started
            market_time = self.quotes.get(symbol, (0,))[0]
            if position and market_time < context - QUOTE_MAX_AGE:
                continue
            self.submit(key, self.recover_history, symbol, start, boundary, position, context, market_time)
            self.candle_checks[symbol] = now + 15
            capacity -= 1

    def schedule_funding(self, now):
        if now < self.next_funding_poll:
            return
        self.next_funding_poll = now + 10
        rows = self.store.db.execute(
            "SELECT DISTINCT symbol,due FROM funding WHERE confirmed IS NULL AND due<=? ORDER BY due",
            (now - 360,)).fetchall()
        grouped = {}
        for symbol, due in rows:
            grouped.setdefault(symbol, set()).add(due)
        capacity = max(0, 4 - sum(kind == "funding" for kind, _ in self.jobs))
        for symbol, times in grouped.items():
            if not capacity:
                break
            if now >= self.funding_checks.get(symbol, 0) and ("funding", symbol) not in self.jobs:
                self.funding_checks[symbol] = now + 300
                self.submit(("funding", symbol), self.delta.funding_history, symbol, times, now)
                capacity -= 1

    def recover_history(self, symbol, start, end, position, context, market_time):
        recover_after = max(position["entered"], position["current_time"]) if position else None
        marks = {}
        coverage = True
        if recover_after is not None and recover_after < market_time:
            # Replay closed full candles, with 5-second mark buckets around the edges.
            # Ignore partial buckets that straddle the last observed mark or reconnect.
            first = int(recover_after + 179.999) // CANDLE_SECONDS * CANDLE_SECONDS
            for lower, upper in ((recover_after, min(first, market_time)), (max(end, first), market_time)):
                if upper <= lower:
                    continue
                lo = int(lower + 4.999) // 5 * 5
                hi = int(upper) // 5 * 5
                rows = list(self.delta.series("MARK:" + symbol, lo, hi, "5s", 5))
                coverage = coverage and len(rows) == max(0, (hi - lo) // 5)
                for row in rows:
                    key = int(row["time"]) // CANDLE_SECONDS * CANDLE_SECONDS
                    marks[key] = min(marks.get(key, float("inf")), number(row["low"], float("inf")))
            if first < end:
                rows = list(self.delta.series("MARK:" + symbol, first, end))
                coverage = coverage and len(rows) == (end - first) // CANDLE_SECONDS
                for row in rows:
                    marks[int(row["time"])] = number(row["low"], float("inf"))
        candles = self.delta.candles(symbol, min(start, end), end)
        return candles, marks, coverage, position and position["id"], context

    def collect(self):
        now = self.clock()
        for key, future in list(self.jobs.items()):
            if not future.done():
                continue
            del self.jobs[key]
            kind, symbol = key
            try:
                result = future.result()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                LOG.warning("market_request_failed", extra={"detail": type(exc).__name__, "symbol": symbol, "job": kind})
                continue
            if kind == "catalog":
                self.markets = result
                with self.store.transaction():
                    old = self.store.json_rows("SELECT data FROM markets WHERE json_extract(data,'$.eligible')=1")
                    for product in old:
                        if product["symbol"] not in result:
                            self.store.db.execute("UPDATE markets SET data=? WHERE symbol=?",
                                                  (dump({**product, "eligible": False}), product["symbol"]))
                    self.store.db.executemany("INSERT OR REPLACE INTO markets VALUES (?,?)",
                                              ((s, dump(p)) for s, p in result.items()))
            elif kind == "funding":
                with self.store.transaction():
                    for due, (rate, mark) in sorted(result.items()):
                        self.portfolio.confirm_funding(symbol, due, rate, mark, "Delta India published funding history", now)
            elif kind == "book":
                if now - QUOTE_MAX_AGE <= result[0] <= now + 1:
                    self.depth_cache[symbol] = result
            elif kind == "history" and self.connected:
                self.apply_history(symbol, result, now)

    def apply_history(self, symbol, result, now):
        candles, marks, coverage, trade_id, context = result
        if context != self.connection_started:
            return
        catching_up = symbol not in self.recovered
        if catching_up and not coverage:
            self.recovery_unverified.add(symbol)
            LOG.warning("market_recovery_incomplete", extra={"symbol": symbol})
        with self.store.transaction():
            by_time = {candle.time: candle for candle in candles}
            for bar_time in sorted(set(by_time) | set(marks)):
                position = self.portfolio.position(symbol) if trade_id else None
                if (position and position["id"] == trade_id and not position["exit_trigger"]
                        and marks.get(bar_time, float("inf")) <= position["stop"]):
                    position["exit_trigger"] = {"time": max(bar_time, position["entered"]),
                                                "price": marks[bar_time], "reason": "recovered_atr_stop"}
                    self.portfolio.save_position(position)
                candle = by_time.get(bar_time)
                if candle and coverage:
                    self.portfolio.ingest_candle(symbol, candle, now, accept_signals=not catching_up)
                    self.last_candle[symbol] = max(self.last_candle.get(symbol, 0), candle.time)
        if coverage:
            self.recovered.add(symbol)
            self.recovery_positions.pop(symbol, None)
            self.recovery_unverified.discard(symbol)

    def consume(self):
        batch = []
        try:
            batch.append(self.events.get(timeout=0.15))
            # Sequence and sort only simultaneous fills; preserve market stream order.
            while len(batch) < 1_000:
                batch.append(self.events.get_nowait())
        except Empty:
            pass
        if not batch:
            return
        now = self.clock()
        positions = {p["symbol"]: p for p in self.portfolio.positions()}
        timeline = []
        for event in batch:
            received = event["type"]
            if received in ("connected", "disconnected"):
                self.connected = received == "connected"
                self.connection_started = now if self.connected else 0
                self.last_socket = now if self.connected else 0
                for symbol, position in positions.items():
                    self.recovery_positions.setdefault(symbol, dict(position))
                self.recovered.clear()
                self.recovery_unverified.clear()
                self.forming.clear()
                self.quotes.clear()
                self.depth_cache.clear()
                self.candle_checks.clear()
                # Events already observed before a disconnect can still establish a stop.
                continue
            if not self.connected:
                continue
            self.last_socket = now
            mark, candle = self.market_event(event, now)
            if mark and mark[0] in positions:
                symbol, quote = mark
                timeline.append((quote[0], 1, symbol, quote))
            if candle and candle[0] in self.recovered:
                symbol, bar = candle
                timeline.append((bar.time + CANDLE_SECONDS, 0, symbol, bar))

        actionable = any(kind == 0 or positions[symbol]["exit_trigger"]
                         or value[1] <= positions[symbol]["stop"] for _, kind, symbol, value in timeline)
        if not actionable:
            return
        with self.store.transaction():
            realized = False
            for when, kind, symbol, value in sorted(timeline, key=lambda item: item[:3]):
                if kind == 0:
                    self.portfolio.ingest_candle(symbol, value, now, accept_signals=self.connected)
                    self.last_candle[symbol] = max(self.last_candle.get(symbol, 0), value.time)
                    continue
                position = self.portfolio.position(symbol)
                if not position or when < position["current_time"]:
                    continue
                _, mark, bids, asks = value
                if mark > position["stop"] and not position["exit_trigger"]:
                    continue
                position["funding_rate"] = self.funding.get(symbol, {}).get("rate", position["funding_rate"])
                self.portfolio.mark(position, mark, when)
                trigger = position["exit_trigger"]
                earliest = trigger["time"] if trigger["reason"] == "atr_stop" else self.connection_started
                if max(earliest, now - QUOTE_MAX_AGE) <= when and execution(bids, position["quantity"]):
                    mid = (bids[0][0] + asks[0][0]) / 2 if asks else mark
                    trade = self.portfolio.close(position, bids, when, trigger["reason"], mid, record=False)
                    if trade:
                        realized = True
                        self.recovery_positions.pop(symbol, None)
                        self.recovery_unverified.discard(symbol)
                        LOG.info("paper_trade_closed", extra={"symbol": symbol, "reason": trade["reason"]})
            if realized:
                self.portfolio.record_equity(now)
            self.check_new_stops(now)
            self.close_triggered(now)

    def market_event(self, event, now):
        kind = event["type"]
        symbol = event.get("symbol", event.get("sy"))
        when = timestamp(event.get("timestamp", event.get("ts")))
        if not symbol or not now - 40 <= when <= now + 2:
            return None, None
        symbol = symbol.removeprefix("MARK:")
        if kind in ("mark_price", "candlestick_3m"):
            self.last_market = max(self.last_market, when)
        if kind == "mark_price":
            price = number(event.get("price"))
            if price <= 0 or when < self.quotes.get(symbol, (0,))[0]:
                return None, None
            bid, ask = number(event.get("best_bid")), number(event.get("best_ask"))
            bid_qty, ask_qty = number(event.get("bid_qty")), number(event.get("ask_qty"))
            bids = [(bid, bid_qty)] if bid > 0 and bid_qty > 0 else []
            asks = [(ask, ask_qty)] if ask > 0 and ask_qty > 0 and ask >= bid else []
            self.quotes[symbol] = (when, price, bids, asks)
            return (symbol, self.quotes[symbol]), None
        if kind == "candlestick_3m":
            try:
                candle = Candle(int(timestamp(event["candle_start_time"])), number(event["open"]),
                                number(event["high"]), number(event["low"]), number(event["close"]),
                                number(event.get("volume")))
            except (KeyError, ValueError):
                return None, None
            prior = self.forming.get(symbol)
            if not prior or (candle.time, when) > (prior[0].time, prior[1]):
                self.forming[symbol] = (candle, when)
            if (prior and prior[0].time + CANDLE_SECONDS == candle.time
                    and prior[0].time > self.last_candle.get(symbol, 0)
                    and prior[0].time + CANDLE_SECONDS <= now):
                return None, (symbol, prior[0])
        if kind == "funding_rate":
            interval = int(number(event.get("funding_interval", event.get("fi"))))
            next_due = int(timestamp(event.get("next_funding_realization", event.get("nfr"))))
            rate = number(event.get("funding_rate", event.get("fr")), None)
            if interval >= 300 and next_due > when and rate is not None:
                self.funding[symbol] = {"interval": interval, "next": next_due, "rate": rate / 100}
        return None, None

    def book(self, symbol, now, earliest=0, quantity=0, entry=False):
        quote = self.quotes.get(symbol)
        if not quote or not max(earliest, now - QUOTE_MAX_AGE) <= quote[0] <= now + 1:
            return None
        when, mark, bids, asks = quote
        if bids and (not entry or asks) and (not quantity or execution(asks if entry else bids, quantity)):
            return when, bids, asks, (bids[0][0] + asks[0][0]) / 2 if asks else mark
        depth = self.depth_cache.get(symbol)
        if depth and max(earliest, now - QUOTE_MAX_AGE) <= depth[0] <= now + 1:
            when, bids, asks = depth
            if bids and (not entry or asks) and (not quantity or execution(asks if entry else bids, quantity)):
                self.depth_cache.pop(symbol, None)
                return when, bids, asks, (bids[0][0] + asks[0][0]) / 2 if asks else mark
        self.submit(("book", symbol), self.delta.book, symbol)
        return None

    def check_new_stops(self, now):
        for position in self.portfolio.positions():
            quote = self.quotes.get(position["symbol"])
            if not quote or quote[0] < now - QUOTE_MAX_AGE or quote[0] < position["current_time"]:
                continue
            if position["trailing"] and quote[0] < position["trailing"][-1]["time"]:
                continue
            if quote[1] <= position["stop"]:
                self.portfolio.mark(position, quote[1], quote[0])

    def close_triggered(self, now):
        positions = [p for p in self.portfolio.positions() if p["exit_trigger"]]
        for position in sorted(positions, key=lambda p: (p["exit_trigger"]["time"], p["symbol"])):
            trigger = position["exit_trigger"]
            earliest = max(position["entered"], trigger["time"])
            if trigger["reason"] == "recovered_atr_stop":
                earliest = max(earliest, self.connection_started)
            book = self.book(position["symbol"], now, earliest=earliest, quantity=position["quantity"])
            if book:
                when, bids, _, mid = book
                trade = self.portfolio.close(position, bids, when, trigger["reason"], mid, record=False)
                if trade:
                    self.recovery_positions.pop(position["symbol"], None)
                    self.recovery_unverified.discard(position["symbol"])
                    self.portfolio.record_equity(now)
                    LOG.info("paper_trade_closed", extra={"symbol": trade["symbol"], "reason": trade["reason"]})

    def fill_signals(self):
        now = self.clock()
        if not self.connected or now - self.last_socket > 35 or now - self.last_market > 15:
            return
        positions = self.portfolio.positions()
        if any(p["symbol"] not in self.recovered or p["symbol"] in self.recovery_unverified
               or self.quotes.get(p["symbol"], (0,))[0] < now - QUOTE_MAX_AGE for p in positions):
            return
        if not self.store.db.execute("SELECT 1 FROM signals WHERE status='pending' LIMIT 1").fetchone():
            return
        with self.store.transaction():
            for position in positions:
                quote = self.quotes.get(position["symbol"])
                if quote and quote[0] >= now - QUOTE_MAX_AGE:
                    self.portfolio.mark(position, quote[1], quote[0])
            for signal in self.portfolio.pending(now):
                symbol = signal["symbol"]
                product = self.markets.get(symbol)
                if symbol not in self.recovered or not product:
                    continue
                quote = self.quotes.get(symbol)
                if not quote:
                    continue
                # Ask for depth when one level cannot plausibly cover the target.
                target = self.portfolio.summary()["margin"] * 20
                quantity = int(target / (quote[1] * product["multiplier"] * product["fx"])) if product["eligible"] else 0
                book = self.book(symbol, now, earliest=signal["candle"] + CANDLE_SECONDS,
                                 quantity=0 if quantity < product["minimum"] else quantity, entry=True)
                if not book:
                    continue
                when, bids, asks, _ = book
                position = self.portfolio.enter(signal, product, asks, bids, when, self.funding.get(symbol, {}), now)
                if position:
                    self.portfolio.record_equity(now)
                    LOG.info("paper_trade_opened", extra={"symbol": symbol})

    def manage_commands(self):
        now = self.clock()
        row = self.store.db.execute("""SELECT * FROM commands WHERE status IN ('pending','processing')
                                      ORDER BY submitted,id LIMIT 1""").fetchone()
        if not row:
            return
        command = load(row["data"])
        if row["status"] == "pending":
            with self.store.transaction():
                self.portfolio.set_status("pause", now)
                self.store.db.execute("UPDATE commands SET status='processing' WHERE id=?", (row["id"],))
        with self.store.transaction():
            positions = self.portfolio.positions()
            quotes = {}
            for position in positions:
                book = self.book(position["symbol"], now, earliest=row["submitted"], quantity=position["quantity"])
                if book:
                    quotes[position["symbol"]] = book
            if len(quotes) != len(positions) and row["action"] == "restart":
                message = "Waiting for fresh executable bids for " + ", ".join(
                    p["symbol"] for p in positions if p["symbol"] not in quotes)
                if command.get("message") != message:
                    self.store.db.execute("UPDATE commands SET data=? WHERE id=?", (dump({"message": message}), row["id"]))
                return
            for position in sorted((p for p in positions if p["symbol"] in quotes),
                                   key=lambda p: (quotes[p["symbol"]][0], p["symbol"])):
                when, bids, _, mid = quotes[position["symbol"]]
                reason = position["exit_trigger"]["reason"] if position["exit_trigger"] else row["action"]
                self.portfolio.close(position, bids, when, reason, mid, record=False)
            if quotes:
                self.portfolio.record_equity(now)
            if row["action"] == "emergency" and self.portfolio.positions():
                return
            if row["action"] == "restart":
                session = self.portfolio.finish_restart(now)
                data = {"message": "Previous session archived. Scanning for fresh signals.", "new_session": session["id"]}
            else:
                data = {"message": "Paper positions closed. New entries remain paused."}
            self.store.db.execute("UPDATE commands SET status='done',data=? WHERE id=?", (dump(data), row["id"]))
            LOG.info("strategy_command_completed", extra={"action": row["action"]})

    def checkpoint(self):
        now = self.clock()
        if now < self.health_check:
            return
        self.health_check = now + 5
        with self.store.transaction():
            for position in self.portfolio.positions():
                quote = self.quotes.get(position["symbol"])
                if quote and quote[0] >= position["current_time"]:
                    self.portfolio.mark(position, quote[1], quote[0])
                    position = self.portfolio.position(position["symbol"])
                self.portfolio.note_funding(position, now, self.funding.get(position["symbol"], {}).get("rate"))
            self.close_triggered(now)
            session = self.portfolio.session()
            if self.portfolio.positions() or now - (self.store.setting("last_equity_point", 0)) >= 180:
                if now - self.store.setting("last_equity_point", 0) >= 60:
                    self.portfolio.record_equity(now)
                    self.store.put("last_equity_point", now)
            connected = self.connected and now - self.last_socket < 35
            positions = self.portfolio.positions()
            recovering = (not connected or now - self.last_market > 15 or not self.recovered
                          or any(p["symbol"] not in self.recovered or p["symbol"] in self.recovery_unverified
                                 or self.quotes.get(p["symbol"], (0,))[0] < now - QUOTE_MAX_AGE
                                 for p in positions))
            self.store.put("health", {
                "started": self.started, "connected": connected, "recovering": recovering,
                "market_updated": self.last_market or None, "last_candle": max(self.last_candle.values(), default=0) or None,
                "scanned": len(self.recovered), "universe": len(self.markets_active),
                "incomplete": sorted(self.recovery_unverified & {p["symbol"] for p in positions}),
                "session": session["id"],
            })
            self.store.heartbeat(now)
