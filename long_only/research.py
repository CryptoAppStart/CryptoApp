"""Chronological multi-instrument backtests isolated from the live portfolio."""

import logging
import time
from collections import defaultdict
from datetime import datetime, timezone
from itertools import groupby
from urllib.error import HTTPError

from .delta import Delta
from .portfolio import Portfolio
from .store import Store, closed_positions, dump, load
from .strategy import CANDLE_SECONDS, STARTING_CAPITAL, WARMUP, Candle, configure, money

LOG = logging.getLogger(__name__)
LIMITATIONS = [
    "The universe and contract specifications use the current published catalog. Delisted instruments and older rules may be missing.",
    "OHLC candles cannot reconstruct intrabar quotes, order-book depth or stop fills. The opening price models gaps, and prior-bar volume and configurable spread model execution.",
    "Stops use historical trade lows as a proxy for the live mark-price trigger. Zero-volume or missing future execution observations carry an unfilled stop forward.",
    "Open positions at the end are marked to market and are shown separately from closed trades.",
    "Funding uses published rates at the scheduled boundary and the mark candle open when available. Missing observations remain pending.",
    "A gap in an instrument's candles resets indicator warm-up and is never filled with synthetic candles.",
]


def sample_book(price, previous, product, config, quantity=None):
    if not previous or previous.volume <= 0:
        return None
    lot = product["lot"]
    capacity = max(lot, int(previous.volume * config["backtest_participation"] / lot) * lot)
    half = config["backtest_spread_bps"] / 20_000
    impact = config["backtest_impact_bps"] / 10_000
    if quantity is not None:
        adverse = min(0.35, half + impact * max(1, quantity / capacity))
        return [(price * (1 - adverse), quantity)], [(price * (1 + adverse), quantity)]
    levels = [(price * (1 - half), capacity), (price * (1 - half - impact), capacity)]
    return levels, [(price * (1 + half), capacity), (price * (1 + half + impact), capacity)]


def performance(trades, summary, equity):
    wins = [t["net"] for t in trades if t["net"] > 0]
    losses = [t["net"] for t in trades if t["net"] < 0]
    by_coin, by_month = defaultdict(list), defaultdict(list)
    for trade in trades:
        by_coin[trade["symbol"]].append(trade["net"])
        month = datetime.fromtimestamp(trade["exited"], timezone.utc).strftime("%Y-%m")
        by_month[month].append(trade["net"])

    def breakdown(groups):
        return [{"group": key, "trades": len(values), "net": money(sum(values)),
                 "wins": sum(value > 0 for value in values)} for key, values in sorted(groups.items())]

    return {
        "gross_profit": money(sum(max(0, trade["gross"]) for trade in trades)),
        "gross_loss": money(sum(min(0, trade["gross"]) for trade in trades)),
        "gross_pnl": summary["gross"], "net_profit": money(sum(wins)), "net_loss": money(sum(losses)),
        "net_pnl": summary["realized"], "equity": summary["equity"],
        "return_on_capital": summary["equity"] / summary["starting_capital"] - 1,
        "total_trades": len(trades), "winning_trades": len(wins), "losing_trades": len(losses),
        "win_rate": summary["win_rate"], "average_win": money(sum(wins) / len(wins)) if wins else 0,
        "average_loss": money(sum(losses) / len(losses)) if losses else 0,
        "profit_factor": sum(wins) / -sum(losses) if losses else None,
        "expectancy": money(summary["realized"] / len(trades)) if trades else 0,
        "max_drawdown": summary["max_drawdown"], "max_consecutive_losses": summary["max_consecutive_losses"],
        "highest_level": summary["highest_level"], "fees": summary["fees"], "gst": summary["gst"],
        "slippage": money(sum(t["slippage"] for t in trades)), "funding": summary["confirmed_funding"],
        "pending_funding": summary["pending_funding"], "unresolved_funding": summary["unresolved_funding"],
        "coins": breakdown(by_coin), "monthly": breakdown(by_month), "equity_curve": equity, "trades": trades,
    }


def simulate(rows, products, funding, start, end, capital, config, stop=None):
    store = Store(":memory:")
    store.migrate()
    portfolio = Portfolio(store)
    previous = {}
    coverage = defaultdict(int)
    with store.transaction():
        store.put("config", config)
        portfolio.initialize(start, capital, "running")
        for bar_time, group in groupby(rows, key=lambda item: item[1].time):
            if stop and stop.is_set():
                raise InterruptedError("Backtest interrupted")
            bars = dict(group)
            if bar_time >= end:
                break
            if bar_time >= start:
                for symbol in sorted(bars):
                    coverage[symbol] += 1
                # Gap exits are known at the open and release capital before open fills.
                for position in portfolio.positions():
                    symbol = position["symbol"]
                    candle = bars.get(symbol)
                    if not candle or (not position["exit_trigger"] and candle.open > position["stop"]):
                        continue
                    book = sample_book(candle.open, previous.get(symbol), products[symbol], config, position["quantity"])
                    if book:
                        portfolio.close(position, book[0], bar_time, "atr_stop", candle.open, record=False)

                # Funding is charged to positions held across the boundary, before new entries.
                for position in portfolio.positions():
                    symbol = position["symbol"]
                    portfolio.note_funding(position, bar_time)
                    if (symbol, bar_time) in funding:
                        rate, mark = funding[symbol, bar_time]
                        portfolio.confirm_funding(symbol, bar_time, rate, mark, "Delta India published funding history", bar_time)

                for signal in portfolio.pending(bar_time):
                    symbol = signal["symbol"]
                    candle = bars.get(symbol)
                    if not candle:
                        continue
                    book = sample_book(candle.open, previous.get(symbol), products[symbol], config)
                    if book:
                        portfolio.enter(signal, products[symbol], book[1], book[0], bar_time, {}, bar_time)
                    portfolio.signal_result(signal, "No next-open liquidity")

                # During-bar stops use the already active stop and 3-minute OHLC low.
                for position in portfolio.positions():
                    symbol = position["symbol"]
                    candle = bars.get(symbol)
                    if not candle:
                        continue
                    if candle.low <= position["stop"] or position["exit_trigger"]:
                        reference = min(candle.open, position["stop"])
                        book = sample_book(reference, previous.get(symbol), products[symbol], config, position["quantity"])
                        if book:
                            portfolio.close(position, book[0], bar_time + CANDLE_SECONDS - 1,
                                            "atr_stop", reference, record=False)
                            continue
                        portfolio.mark(position, reference, bar_time + CANDLE_SECONDS - 1)
                    else:
                        portfolio.mark(position, candle.close, bar_time + CANDLE_SECONDS - 1)

            for symbol, candle in sorted(bars.items()):
                close_time = bar_time + CANDLE_SECONDS
                portfolio.ingest_candle(symbol, candle, close_time,
                                         accept_signals=start <= close_time < end, persist=False)
                previous[symbol] = candle
            if bar_time >= start:
                portfolio.record_equity(bar_time + CANDLE_SECONDS)

        session = portfolio.session()
        summary = portfolio.summary(session)
        report = performance(closed_positions(store, session["id"]), summary, portfolio.equity(session["id"]))
        report.update(
            open_positions=portfolio.positions(), coverage=dict(coverage),
            missing_bars={symbol: max(0, (end - start) // CANDLE_SECONDS - coverage[symbol])
                          for symbol in products},
            limitations=LIMITATIONS, start=start, end=end, starting_capital=capital, config=config,
        )
    store.db.close()
    return report


def validate_request(body, config, products, now):
    selection = body.get("symbols")
    eligible = {p["symbol"] for p in products if p["eligible"]}
    if selection is None:
        selection = sorted(eligible)
    if (not isinstance(selection, list) or not selection
            or any(not isinstance(symbol, str) or symbol not in eligible for symbol in selection)):
        raise ValueError("Select eligible futures symbols after the worker loads the exchange catalog")
    start, end = body.get("start"), body.get("end")
    if (type(start) is not int or type(end) is not int or not 0 < start < end <= now
            or start % CANDLE_SECONDS or end % CANDLE_SECONDS):
        raise ValueError("Use a historical date range aligned to completed 3-minute candles")
    count = len(set(selection))
    if (end - start) // CANDLE_SECONDS * count > 3_500_000:
        raise ValueError("Choose a shorter range or fewer instruments (maximum 3.5 million instrument candles per job)")
    capital = body.get("capital", STARTING_CAPITAL)
    if type(capital) not in (int, float) or not 1 <= capital <= 1e9:
        raise ValueError("Starting capital must be between INR 1 and INR 1,000,000,000")
    updates = body.get("config", {})
    if not isinstance(updates, dict):
        raise ValueError("Invalid research configuration")
    return {"symbols": sorted(set(selection)), "start": start, "end": end, "capital": capital,
            "config": configure(config, updates)}


def generate_report(store, request, stop, delta=None, progress=None):
    delta = delta or Delta()
    products = {}
    for symbol in request["symbols"]:
        product = store.json_row("SELECT data FROM markets WHERE symbol=?", (symbol,))
        if product:
            products[symbol] = product
    start, end = request["start"], request["end"]
    warm = max(0, start - (WARMUP + 10) * CANDLE_SECONDS)
    funding = {}
    failed = []
    for index, (symbol, product) in enumerate(products.items()):
        if stop.is_set():
            raise InterruptedError("Backtest interrupted")
        try:
            # Fetch each page separately so large jobs remain bounded on Lightsail.
            cursor = warm
            while cursor < end:
                last = min(cursor + 1900 * CANDLE_SECONDS, end)
                count = store.db.execute("SELECT COUNT(*) FROM candles WHERE symbol=? AND time>=? AND time<?",
                                         (symbol, cursor, last)).fetchone()[0]
                if count < (last - cursor) // CANDLE_SECONDS:
                    candles = delta.candles(symbol, cursor, last)
                    with store.transaction():
                        store.db.executemany("INSERT OR IGNORE INTO candles VALUES (?,?,?,?,?,?,?)",
                                             [(symbol, c.time, c.open, c.high, c.low, c.close, c.volume)
                                              for c in candles])
                cursor = last
                if stop.wait(0.1):
                    raise InterruptedError("Backtest interrupted")
            interval = product["funding_interval"]
            if interval:
                first = ((start - product["funding_anchor"] % interval) // interval + 1) * interval + product["funding_anchor"] % interval
                observations = delta.funding_history(symbol, range(first, end, interval), time.time())
                funding.update({(symbol, due): observation for due, observation in observations.items()})
        except HTTPError as exc:
            if exc.code == 429:
                raise RuntimeError("Delta rate-limited the historical request. Try a shorter range or fewer instruments.") from exc
            failed.append(symbol)
        except (OSError, ValueError) as exc:
            if isinstance(exc, InterruptedError):
                raise
            failed.append(symbol)
        if progress:
            progress(index + 1, len(products))

    placeholders = ",".join("?" for _ in products)
    rows = store.db.execute(f"""
        SELECT symbol,time,open,high,low,close,volume FROM candles
        WHERE symbol IN ({placeholders}) AND time>=? AND time<? ORDER BY time,symbol
    """, (*products, warm, end))
    report = simulate(((row[0], Candle(*row[1:])) for row in rows), products, funding, start, end,
                      request["capital"], request["config"], stop)
    report["unavailable_requests"] = failed
    return report


def run_jobs(path, stop):
    store = Store(path)
    try:
        while not stop.is_set():
            job = store.db.execute("SELECT * FROM reports WHERE status IN ('queued','running') ORDER BY submitted LIMIT 1").fetchone()
            if not job:
                stop.wait(2)
                continue
            request = load(job["data"])["request"]

            def progress(done, total):
                with store.transaction():
                    store.db.execute("UPDATE reports SET data=? WHERE id=?",
                                     (dump({"request": request, "progress": [done, total]}), job["id"]))

            with store.transaction():
                store.db.execute("UPDATE reports SET status='running' WHERE id=?", (job["id"],))
            try:
                report = generate_report(store, request, stop, progress=progress)
                status, data = "done", {"request": request, "result": report}
            except InterruptedError:
                return
            except Exception as exc:
                LOG.warning("backtest_failed", extra={"detail": type(exc).__name__})
                status = "failed"
                message = str(exc) if type(exc) is RuntimeError else "Historical data could not be processed."
                data = {"request": request, "error": message}
            with store.transaction():
                store.db.execute("UPDATE reports SET status=?,data=? WHERE id=?", (status, dump(data), job["id"]))
    finally:
        store.db.close()
