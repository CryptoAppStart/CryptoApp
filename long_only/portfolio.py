"""Persistent paper portfolio. Call mutations inside a Store transaction."""

from uuid import uuid4

from .store import closed_positions, dump, funding_summary
from .strategy import (CANDLE_SECONDS, MAX_POSITIONS, SIGNAL_SECONDS, STARTING_CAPITAL,
                       execution, fees, indicator, margin_for, money, size_entry)


class Portfolio:
    def __init__(self, store):
        self.store = store
        self.db = store.db

    def initialize(self, now, capital=STARTING_CAPITAL, status="stopped"):
        if self.store.setting("current_session") is None:
            self.new_session(now, capital, status)

    def new_session(self, now, capital=STARTING_CAPITAL, status="running"):
        session = {
            "id": str(uuid4()), "started": now, "ended": None, "starting_capital": capital,
            "level": 0, "losses": 0, "realized": 0, "peak": capital, "max_drawdown": 0,
            "highest_level": 0, "max_consecutive_losses": 0, "escalation_history": [], "cap_history": [],
            "entered_after": now, "status": status,
        }
        self.db.execute("INSERT INTO sessions VALUES (?,?,NULL,?)", (session["id"], now, dump(session)))
        self.store.put("current_session", session["id"])
        self.record_equity(now)
        return session

    def session(self):
        return self.store.json_row("SELECT data FROM sessions WHERE id=?",
                                   (self.store.setting("current_session"),))

    def save_session(self, session):
        self.db.execute("UPDATE sessions SET data=?, ended=? WHERE id=?",
                        (dump(session), session["ended"], session["id"]))

    def positions(self):
        return self.store.json_rows("SELECT data FROM positions ORDER BY symbol")

    def position(self, symbol):
        return self.store.json_row("SELECT data FROM positions WHERE symbol=?", (symbol,))

    def save_position(self, position):
        self.db.execute("INSERT OR REPLACE INTO positions VALUES (?,?)", (position["symbol"], dump(position)))

    def cancel_orders(self, session, reason):
        self.db.execute("UPDATE signals SET status=? WHERE session=? AND status='pending'", (reason, session))

    def set_status(self, action, now):
        session = self.session()
        session["status"] = {"start": "running", "pause": "paused", "resume": "running", "stop": "stopped"}[action]
        session["entered_after"] = now
        self.cancel_orders(session["id"], "cancelled")
        self.save_session(session)

    def summary(self, session=None, positions=None):
        session = session or self.session()
        current = session["id"] == self.store.setting("current_session") and session["ended"] is None
        positions = (self.positions() if current else []) if positions is None else positions
        result = funding_summary(self.store, session["id"])
        totals = self.db.execute("""
            SELECT COUNT(*), COALESCE(SUM(json_extract(data,'$.gross')),0),
                   COALESCE(SUM(json_extract(data,'$.fees')),0),
                   COALESCE(SUM(json_extract(data,'$.gst')),0),
                   COALESCE(SUM(CASE WHEN json_extract(data,'$.net')>0 THEN 1 ELSE 0 END),0)
            FROM trades WHERE session=?
        """, (session["id"],)).fetchone()
        used = sum(p["margin"] for p in positions)
        gross = sum((p["current_price"] - p["entry_price"]) * p["units_inr"] for p in positions)
        entry_fee = sum(p["entry_fee"] for p in positions)
        entry_gst = sum(p["entry_gst"] for p in positions)
        open_funding = sum(p["confirmed_funding"] for p in positions)
        equity = session["starting_capital"] + session["realized"] + gross - entry_fee - entry_gst + open_funding
        available = session["starting_capital"] + session["realized"] - used - entry_fee - entry_gst + open_funding
        return {
            **session, **result, "provisional": bool(result["unresolved_funding"]), "used": used,
            "equity": money(equity), "available": money(min(available, equity - used)),
            "unrealized": money(gross), "unrealized_net": money(gross - entry_fee - entry_gst + open_funding),
            "gross": money(totals[1]), "fees": money(totals[2] + entry_fee),
            "gst": money(totals[3] + entry_gst), "trades": totals[0], "wins": totals[4],
            "win_rate": totals[4] / totals[0] if totals[0] else 0,
            "margin": margin_for(session["level"]), "active": len(positions), "max_positions": MAX_POSITIONS,
        }

    def record_equity(self, now):
        session = self.session()
        summary = self.summary(session)
        session["peak"] = max(session["peak"], summary["equity"])
        drawdown = max(0, (session["peak"] - summary["equity"]) / session["peak"])
        session["max_drawdown"] = max(session["max_drawdown"], drawdown)
        self.save_session(session)
        self.db.execute("INSERT OR REPLACE INTO equity VALUES (?,?,?,?)",
                        (session["id"], now, summary["equity"], drawdown))
        return drawdown

    def ingest_candle(self, symbol, candle, now, accept_signals=True, persist=True):
        if persist:
            self.db.execute("INSERT OR IGNORE INTO candles VALUES (?,?,?,?,?,?,?)",
                            (symbol, candle.time, candle.open, candle.high, candle.low, candle.close, candle.volume))
        previous = self.store.json_row("SELECT data FROM scanner WHERE symbol=?", (symbol,))
        if previous and previous["time"] >= candle.time:
            return
        state = indicator(previous, candle)
        state.update(symbol=symbol)
        self.db.execute("INSERT OR REPLACE INTO scanner VALUES (?,?)", (symbol, dump(state)))
        closed = candle.time + CANDLE_SECONDS
        position = self.position(symbol)
        if position and closed > position["entered"] and not position["exit_trigger"]:
            stop = candle.close - position["distance"]
            if stop > position["stop"]:
                position["stop"] = stop
                position["trailing"].append({"time": closed, "stop": stop})
                self.save_position(position)
        session = self.session()
        if (accept_signals and state["signal"] and session["status"] == "running"
                and session["entered_after"] <= closed <= now <= closed + SIGNAL_SECONDS):
            self.db.execute("INSERT OR IGNORE INTO signals VALUES (?,?,?,?,?)",
                            (session["id"], symbol, candle.time, "pending",
                             dump({"atr": state["atr"], "confirmed": closed})))

    def pending(self, now):
        session = self.session()["id"]
        self.db.execute("UPDATE signals SET status='expired' WHERE session=? AND status='pending' AND candle<?",
                        (session, now - CANDLE_SECONDS - SIGNAL_SECONDS))
        return self.db.execute("SELECT * FROM signals WHERE session=? AND status='pending' ORDER BY candle,symbol",
                               (session,)).fetchall()

    def signal_result(self, signal, status):
        self.db.execute("UPDATE signals SET status=? WHERE session=? AND symbol=? AND candle=? AND status='pending'",
                        (status, signal["session"], signal["symbol"], signal["candle"]))

    def enter(self, signal, product, asks, bids, price_time, funding, now):
        session = self.session()
        symbol = signal["symbol"]
        closed = signal["candle"] + CANDLE_SECONDS
        current = self.db.execute(
            "SELECT status FROM signals WHERE session=? AND symbol=? AND candle=?",
            (signal["session"], symbol, signal["candle"])).fetchone()
        if not current or current["status"] != "pending":
            return None
        if not (session["id"] == signal["session"] and session["status"] == "running"
                and session["entered_after"] <= closed <= price_time <= now <= closed + SIGNAL_SECONDS):
            self.signal_result(signal, "stale")
            return None
        positions = self.positions()
        summary = self.summary(session, positions)
        config = self.store.config()
        level = min(session["level"], config["max_level"])
        margin = margin_for(level)
        risk_drawdown = max(0, (session["peak"] - summary["equity"]) / session["peak"])
        reason = None
        if any(p["exit_trigger"] for p in positions):
            reason = "Existing stop awaits an executable price"
        elif self.position(symbol):
            reason = "Position already open"
        elif len(positions) >= MAX_POSITIONS:
            reason = "No available position slots"
        elif risk_drawdown >= config["drawdown_limit"] or session["max_drawdown"] >= config["drawdown_limit"]:
            reason = "Portfolio drawdown limit reached"
        elif summary["available"] < margin:
            reason = "Insufficient available margin"
        if reason:
            self.signal_result(signal, reason)
            return None
        data, reason = size_entry(product, asks, bids, self.store.json_row(
            "SELECT data FROM signals WHERE session=? AND symbol=? AND candle=?",
            (session["id"], symbol, signal["candle"]))["atr"], margin, config, funding.get("rate"))
        if reason:
            self.signal_result(signal, reason)
            return None
        if summary["available"] < margin + data["entry_fee"] + data["entry_gst"]:
            self.signal_result(signal, "Insufficient available margin after entry costs")
            return None
        position = {
            **data, "symbol": symbol, "id": str(uuid4()), "session": session["id"],
            "signal_candle": signal["candle"], "entered": price_time, "entry_level": level,
            "current_price": data["entry_price"], "current_time": price_time,
            "exit_trigger": None, "trailing": [], "confirmed_funding": 0,
            "funding_interval": funding.get("interval", product.get("funding_interval", 0)),
            "funding_anchor": funding.get("next", product.get("funding_anchor", 0)),
            "funding_cursor": price_time, "funding_rate": funding.get("rate"),
        }
        self.save_position(position)
        self.signal_result(signal, "filled")
        return position

    def mark(self, position, price, when):
        if when < position["current_time"]:
            return
        position.update(current_price=price, current_time=when)
        if price <= position["stop"] and position["exit_trigger"] is None:
            position["exit_trigger"] = {"time": when, "price": price, "reason": "atr_stop"}
        self.save_position(position)

    def note_funding(self, position, until, estimate=None, inclusive=True):
        interval = position["funding_interval"]
        if not interval:
            return
        cursor = position["funding_cursor"]
        offset = position["funding_anchor"] % interval
        due = ((int(cursor) - offset) // interval + 1) * interval + offset
        while due < until or inclusive and due == until:
            amount = None if estimate is None else money(-position["current_price"] * position["units_inr"] * estimate)
            data = {"estimate": amount, "units_inr": position["units_inr"]}
            self.db.execute("INSERT OR IGNORE INTO funding VALUES (?,?,?,?,NULL,NULL,?)",
                            (position["id"], position["session"], position["symbol"], due, dump(data)))
            position["funding_cursor"] = due
            due += interval
        self.save_position(position)

    def close(self, position, bids, when, reason, reference=None, record=True):
        price = execution(bids, position["quantity"])
        current = self.position(position["symbol"])
        if price is None or when < position["entered"] or not current or current["id"] != position["id"]:
            return None
        self.note_funding(position, when, position.get("funding_rate"), inclusive=False)
        funding = funding_summary(self.store, position["session"], position["id"])
        gross = money((price - position["entry_price"]) * position["units_inr"])
        fee, gst = fees(price * position["units_inr"], position["taker_rate"], position["gst_rate"])
        total_fee, total_gst = money(fee + position["entry_fee"]), money(gst + position["entry_gst"])
        net_before_funding = money(gross - total_fee - total_gst)
        session = self.session()
        cap = self.store.config()["max_level"]
        trade = {
            **position, **funding, "exited": when, "exit_price": price, "reason": reason,
            "exit_notional": price * position["units_inr"], "gross": gross, "fees": total_fee,
            "gst": total_gst, "slippage": money(position["entry_slippage"] +
                                                ((reference or bids[0][0]) - price) * position["units_inr"]),
            "net_before_funding": net_before_funding, "net": money(net_before_funding + funding["confirmed_funding"]),
            "cap_at_exit": cap,
        }
        # Do not move to a margin level the remaining portfolio cannot fund.
        others = [p for p in self.positions() if p["id"] != position["id"]]
        funds = self.summary({**session, "realized": money(session["realized"] + trade["net"])}, others)["available"]
        trade["affordable_level"] = max((level for level in range(cap + 1) if margin_for(level) <= funds), default=0)
        self.apply_trade(session, trade)
        self.db.execute("INSERT INTO trades(id,session,symbol,exited,data) VALUES (?,?,?,?,?)",
                        (trade["id"], trade["session"], trade["symbol"], when, dump(trade)))
        self.db.execute("DELETE FROM positions WHERE symbol=?", (position["symbol"],))
        self.save_session(session)
        if record:
            self.record_equity(when)
        return trade

    @staticmethod
    def apply_trade(session, trade):
        session["realized"] = money(session["realized"] + trade["net"])
        previous = session["level"]
        if trade["net"] < 0:
            session["losses"] = min(2, session["losses"] + 1)
            session["current_losing_run"] = session.get("current_losing_run", 0) + 1
            session["max_consecutive_losses"] = max(session["max_consecutive_losses"], session["current_losing_run"])
            allowed = min(trade["cap_at_exit"], trade.get("affordable_level", trade["cap_at_exit"]))
            if session["losses"] == 2 and previous < allowed:
                session["level"] = previous + 1
                session["losses"] = 0
        else:
            session["losses"] = 0
            session["current_losing_run"] = 0
        if trade["net"] > 0 and session["realized"] > 0:
            session["level"] = session["losses"] = 0
        session["highest_level"] = max(session["highest_level"], session["level"])
        if previous != session["level"]:
            session["escalation_history"].append(
                {"time": trade["exited"], "trade": trade["id"], "from": previous, "to": session["level"]})
        trade.update(cumulative_realized=session["realized"], consecutive_losses=session["losses"],
                     level_after=session["level"])

    def confirm_funding(self, symbol, due, rate, mark, source, now):
        rows = self.db.execute("SELECT * FROM funding WHERE symbol=? AND due=? AND confirmed IS NULL",
                               (symbol, due)).fetchall()
        changed = set()
        for row in rows:
            data = self.store.json_row("SELECT data FROM funding WHERE trade=? AND due=?",
                                       (row["trade"], due))
            amount = money(-data["units_inr"] * mark * rate)
            audit = {**data, "rate": rate, "mark": mark, "source": source, "previous_estimate": data["estimate"],
                     "amount": amount, "session": row["session"], "symbol": symbol}
            self.db.execute("UPDATE funding SET amount=?, confirmed=?, data=? WHERE trade=? AND due=?",
                            (amount, now, dump(audit), row["trade"], due))
            self.db.execute("INSERT INTO funding_adjustments VALUES (?,?,?,?)",
                            (row["trade"], due, now, dump(audit)))
            position = self.position(symbol)
            if position and position["id"] == row["trade"] and position["session"] == row["session"]:
                position["confirmed_funding"] = money(position["confirmed_funding"] + amount)
                self.save_position(position)
            else:
                changed.add(row["session"])
        for session_id in sorted(changed):
            session = self.store.json_row("SELECT data FROM sessions WHERE id=?", (session_id,))
            self.replay_closed_accounting(session)
        if rows and any(row["session"] == self.store.setting("current_session") for row in rows):
            self.record_equity(now)
        return len(rows)

    def set_cap(self, cap, now):
        session = self.session()
        event = {"time": now, "cap": cap}
        session.setdefault("cap_history", []).append(event)
        self.apply_cap(session, event)
        self.save_session(session)

    @staticmethod
    def apply_cap(session, event):
        if session["level"] > event["cap"]:
            session["escalation_history"].append(
                {"time": event["time"], "from": session["level"], "to": event["cap"], "reason": "configuration"})
            session["level"] = event["cap"]
            session["losses"] = 0

    def replay_closed_accounting(self, session):
        previous_high = session["highest_level"]
        session.update(realized=0, level=0, losses=0, max_consecutive_losses=0, current_losing_run=0,
                       highest_level=previous_high, escalation_history=[])
        changes = iter(session.get("cap_history", []))
        next_change = next(changes, None)
        for trade in closed_positions(self.store, session["id"]):
            while next_change and next_change["time"] <= trade["exited"]:
                self.apply_cap(session, next_change)
                next_change = next(changes, None)
            funding = funding_summary(self.store, session["id"], trade["id"])
            trade.update(**funding, net=money(trade["net_before_funding"] + funding["confirmed_funding"]))
            self.apply_trade(session, trade)
            self.db.execute("UPDATE trades SET data=? WHERE id=?", (dump(trade), trade["id"]))
        while next_change:
            self.apply_cap(session, next_change)
            next_change = next(changes, None)
        if session["ended"] is not None:
            value = money(session["starting_capital"] + session["realized"])
            peak = max(session["peak"], value)
            drawdown = max(0, (peak - value) / peak)
            session.update(peak=peak, max_drawdown=max(session["max_drawdown"], drawdown))
            self.db.execute("INSERT OR REPLACE INTO equity VALUES (?,?,?,?)",
                            (session["id"], session["ended"], value, drawdown))
        self.save_session(session)

    def finish_restart(self, now):
        if self.positions():
            raise ValueError("Executable prices are required to close every paper position")
        session = self.session()
        self.record_equity(now)
        session = self.session()
        session.update(ended=now, status="archived")
        self.save_session(session)
        return self.new_session(now)

    def equity(self, session):
        rows = self.db.execute("SELECT time,value,drawdown FROM equity WHERE session=? ORDER BY time", (session,))
        return [dict(row) for row in rows]
