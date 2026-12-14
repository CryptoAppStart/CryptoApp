"""Serve the existing terminal and the Long Only API on the same loopback port."""

import argparse
import csv
import fcntl
import io
import json
import logging
import os
import signal
import socket
import sqlite3
import time
from contextlib import closing
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from .portfolio import Portfolio
from .research import LIMITATIONS, performance, run_jobs, validate_request
from .store import Store, closed_positions, dump, load
from .strategy import configure
from .worker import Worker

LOG = logging.getLogger(__name__)
API = "/api/long-only"
DEFAULT_ORIGIN = "https://cryptoapp.tailf6ef97.ts.net"
JOURNAL = (
    "id", "session", "symbol", "entered", "exited", "entry_price", "exit_price", "margin", "leverage",
    "quantity", "notional", "exit_notional", "entry_atr", "distance", "initial_stop", "trailing",
    "stop", "gross", "fees", "gst", "slippage", "confirmed_funding", "pending_funding", "unresolved_funding",
    "net", "entry_level", "consecutive_losses", "level_after", "cumulative_realized", "reason",
)


def csv_data(rows, fields):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(fields)
    for row in rows:
        writer.writerow([dump(row[k]) if isinstance(row.get(k), (list, dict)) else row.get(k) for k in fields])
    return buffer.getvalue().encode("utf-8")


def state(store, now):
    portfolio = Portfolio(store)
    session = portfolio.session()
    health = store.setting("health", {})
    heartbeat = health.get("heartbeat", 0)
    fresh = now - heartbeat <= 20
    quotes = portfolio.positions()
    for p in quotes:
        p["unrealized"] = round((p["current_price"] - p["entry_price"]) * p["units_inr"], 2)
        p["quote_stale"] = now - p["current_time"] > 15
    active_command = store.db.execute(
        "SELECT id,session,action,status,data FROM commands WHERE status IN ('pending','processing','failed') "
        "ORDER BY submitted DESC LIMIT 1").fetchone()
    health["heartbeat_fresh"] = fresh
    health["connected"] = fresh and health.get("connected", False)
    health["uptime"] = max(0, int(now - health["started"])) if fresh else None
    health["status"] = session["status"]
    if session["status"] == "running" and (not fresh or health.get("recovering")):
        health["status"] = "recovering"
    scanner = store.json_rows("""
        SELECT scanner.data FROM scanner JOIN markets USING(symbol)
        WHERE json_extract(markets.data,'$.eligible')=1 ORDER BY scanner.symbol
    """)
    orders = [{"symbol": row[0], "candle": row[1], **load(row[2])} for row in store.db.execute(
        "SELECT symbol,candle,data FROM signals WHERE session=? AND status='pending' AND candle>=? ORDER BY candle,symbol",
        (session["id"], now - 210))]
    return {
        "portfolio": portfolio.summary(session, quotes), "positions": quotes, "health": health, "orders": orders,
        "config": store.config(), "scanner": scanner,
        "command": {**dict(active_command), **load(active_command["data"])} if active_command else None,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, db_path, origin, operators, **kwargs):
        self.db_path = db_path
        self.origin = origin
        self.operators = operators
        self.origin_host = urlsplit(origin).netloc
        super().__init__(*args, **kwargs)

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        # APIs are polled frequently and may contain IDs. Keep service logs for actions and failures.
        if not self.path.startswith(API):
            super().log_message(format, *args)

    def list_directory(self, path):
        self.send_error(HTTPStatus.NOT_FOUND)
        return None

    def send_head(self):
        # Only this optional backend serves a terminal with portfolio navigation.
        if urlsplit(self.path).path not in ("/", "/index.html"):
            return super().send_head()
        root = Path(self.directory)
        try:
            chart = (root / "index.html").read_bytes()
            nav = (root / "long-only" / "chart-nav.html").read_bytes()
        except FileNotFoundError:
            return super().send_head()
        chart = chart.replace(b"</head>", b'<link rel="stylesheet" href="/long-only/terminal-nav.css">\n</head>', 1)
        marker = b'<main class="app">'
        chart = chart.replace(marker, marker + b"\n" + nav, 1)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(chart)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        return io.BytesIO(chart)

    def do_GET(self):
        if urlsplit(self.path).path.startswith(API):
            self.dispatch(self.get_api)
        else:
            super().do_GET()

    def do_POST(self):
        if not urlsplit(self.path).path.startswith(API):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.dispatch(self.post_api)

    def dispatch(self, call):
        try:
            store = Store(self.db_path)
            with closing(store.db):
                call(store, urlsplit(self.path))
        except (KeyError, ValueError, UnicodeDecodeError) as exc:
            message = str(exc) if type(exc) is ValueError else "Invalid request"
            self.json_reply({"error": message}, 400)
        except (BrokenPipeError, ConnectionResetError):
            return
        except sqlite3.Error:
            LOG.exception("database_request_failed")
            self.json_reply({"error": "Long Only storage is temporarily unavailable"}, 503)

    def respond(self, content, content_type, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(content)

    def json_reply(self, data, status=200):
        self.respond(dump(data).encode("utf-8"), "application/json; charset=utf-8", status)

    def can_control(self):
        # Tailscale Serve strips client-supplied identity headers and adds its own on
        # authenticated tailnet requests. The HTTP listener is loopback-only.
        return (self.headers.get("Host") == self.origin_host
                and self.headers.get("Tailscale-User-Login", "").casefold() in self.operators)

    def input(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Use application/json")
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 32768:
            raise ValueError("Invalid request size")
        raw = json.loads(self.rfile.read(length), parse_constant=lambda _: None)
        if not isinstance(raw, dict):
            raise ValueError("Expected a JSON object")
        return raw

    def get_api(self, store, url):
        portfolio = Portfolio(store)
        route = url.path[len(API):].strip("/").split("/")
        now = time.time()
        if route == ["health"]:
            health = store.setting("health", {})
            fresh = now - health.get("heartbeat", 0) <= 20
            self.json_reply({"worker": "healthy" if fresh else "unavailable",
                             "heartbeat": health.get("heartbeat"),
                             "connected": fresh and health.get("connected", False)}, 200 if fresh else 503)
        elif route == ["state"]:
            store.db.execute("BEGIN")
            snapshot = state(store, now)
            store.db.execute("COMMIT")
            self.json_reply({**snapshot, "can_control": self.can_control()})
        elif route == ["markets"]:
            result = store.json_rows("SELECT data FROM markets ORDER BY symbol")
            self.json_reply([p for p in result if p["eligible"]])
        elif route == ["candles"]:
            query = parse_qs(url.query)
            symbol = query.get("symbol", ["BTCUSD"])[0]
            rows = store.db.execute("""SELECT time,open,high,low,close,volume FROM candles
                                      WHERE symbol=? ORDER BY time DESC LIMIT 120""", (symbol,)).fetchall()
            self.json_reply([dict(row) for row in reversed(rows)])
        elif route == ["sessions"]:
            store.db.execute("BEGIN")
            result = [portfolio.summary(s) for s in store.json_rows("SELECT data FROM sessions ORDER BY started DESC")]
            store.db.execute("COMMIT")
            self.json_reply(result)
        elif len(route) in (2, 3) and route[0] == "sessions":
            self.get_session(store, portfolio, route[1], route[2:] and route[2], parse_qs(url.query))
        elif route == ["reports"]:
            self.json_reply([{"id": row["id"], "submitted": row["submitted"], "status": row["status"],
                              "request": load(row["request"]), "progress": load(row["progress"]) if row["progress"] else None,
                              "error": row["error"]}
                             for row in store.db.execute("""SELECT id,submitted,status,json_extract(data,'$.request') AS request,
                                 json_extract(data,'$.progress') AS progress,json_extract(data,'$.error') AS error
                                 FROM reports ORDER BY submitted DESC LIMIT 100""")])
        elif len(route) in (2, 3) and route[0] == "reports":
            row = store.db.execute("SELECT * FROM reports WHERE id=?", (route[1],)).fetchone()
            if not row:
                self.json_reply({"error": "Backtesting report not found"}, 404)
                return
            data = load(row["data"])
            if len(route) == 3 and row["status"] == "done":
                self.report_csv(route[2], data["result"])
            else:
                self.json_reply({**dict(row), **data, "data": None})
        elif route == ["research-limitations"]:
            self.json_reply(LIMITATIONS)
        else:
            self.json_reply({"error": "Long Only endpoint not found"}, 404)

    def get_session(self, store, portfolio, session_id, export, query):
        store.db.execute("BEGIN")
        if session_id == "current":
            session_id = store.setting("current_session")
        session = store.json_row("SELECT data FROM sessions WHERE id=?", (session_id,))
        if not session:
            self.json_reply({"error": "Trading session not found"}, 404)
            return
        equity = portfolio.equity(session_id)
        if export == "curves":
            store.db.execute("COMMIT")
            stride = max(1, len(equity) // 4000)
            self.json_reply(equity[::stride] if not equity or (len(equity) - 1) % stride == 0
                            else equity[::stride] + [equity[-1]])
            return
        trades = closed_positions(store, session_id)
        summary = portfolio.summary(session)
        funding = [{
            **dict(row), **load(row["data"]), "data": None,
        } for row in store.db.execute(
            "SELECT * FROM funding WHERE session=? ORDER BY due,symbol,trade", (session_id,))]
        store.db.execute("COMMIT")
        symbol = query.get("symbol", [""])[0]
        result = query.get("result", [""])[0]
        reason = query.get("reason", [""])[0]
        start, end = (float(query.get(key, [default])[0]) for key, default in (("from", 0), ("to", 1e15)))
        filtered = [t for t in trades if (not symbol or t["symbol"] == symbol)
                    and (not reason or t["reason"] == reason) and start <= t["exited"] < end
                    and (not result or result == ("winner" if t["net"] > 0 else "loser" if t["net"] < 0 else "breakeven"))]
        report = performance(trades, summary, equity)
        if export:
            self.report_csv(export, {**report, "trades": filtered, "funding_events": funding})
        else:
            self.json_reply({"summary": summary, "trades": filtered, "funding": funding,
                             "performance": {k: v for k, v in report.items() if k != "trades"}})

    def report_csv(self, mode, report):
        sources = {
            "trades.csv": (report["trades"], JOURNAL),
            "equity.csv": (report["equity_curve"], ("time", "value", "drawdown")),
            "coins.csv": (report["coins"], ("group", "trades", "net", "wins")),
            "monthly.csv": (report["monthly"], ("group", "trades", "net", "wins")),
            "funding.csv": (report.get("funding_events", []),
                            ("trade", "session", "symbol", "due", "amount", "confirmed", "estimate", "rate", "mark", "source")),
            "summary.csv": ([{"metric": key, "value": value} for key, value in report.items()
                             if value is None or type(value) in (int, float)], ("metric", "value")),
        }
        if mode not in sources:
            self.json_reply({"error": "Export not found"}, 404)
            return
        self.respond(csv_data(*sources[mode]), "text/csv; charset=utf-8", filename="long-only-" + mode)

    def post_api(self, store, url):
        if not self.can_control() or self.headers.get("Origin") != self.origin:
            self.json_reply({"error": "A configured CryptoApp tailnet operator is required"}, 403)
            return
        body = self.input()
        now = time.time()
        portfolio = Portfolio(store)
        if url.path == API + "/control":
            action = body.get("action")
            if action not in ("start", "pause", "resume", "stop", "restart", "emergency"):
                raise ValueError("Unknown strategy action")
            request_id = str(UUID(str(body.get("id"))))
            with store.transaction():
                session = portfolio.session()
                existing = store.db.execute("SELECT action,status,data FROM commands WHERE id=?", (request_id,)).fetchone()
                if existing:
                    self.json_reply({"id": request_id, "status": existing["status"], **load(existing["data"])})
                    return
                active = store.db.execute(
                    "SELECT id,action FROM commands WHERE status IN ('pending','processing') LIMIT 1").fetchone()
                if active:
                    if active["action"] == action:
                        self.json_reply({"id": active["id"], "status": "processing"}, 202)
                    else:
                        self.json_reply({"error": "Wait for the current paper-position closure to finish"}, 409)
                    return
                if body.get("session") != session["id"]:
                    self.json_reply({"error": "Trading session changed. Refresh before sending another action."}, 409)
                    return
                status = "pending" if action in ("restart", "emergency") else "done"
                store.db.execute("INSERT INTO commands VALUES (?,?,?,?,?,?)",
                                 (request_id, session["id"], now, action, status, dump({})))
                portfolio.set_status(action if status == "done" else "pause", now)
            LOG.info("strategy_control_accepted", extra={"action": action})
            self.json_reply({"id": request_id, "status": status}, 202 if status == "pending" else 200)
        elif url.path == API + "/config":
            with store.transaction():
                config = configure(store.config(), body)
                store.put("config", config)
                if "max_level" in body:
                    portfolio.set_cap(config["max_level"], now)
            self.json_reply(config)
        elif url.path == API + "/reports":
            products = store.json_rows("SELECT data FROM markets ORDER BY symbol")
            request = validate_request(body, store.config(), products, now)
            report_id = str(uuid4())
            with store.transaction():
                if store.db.execute("SELECT 1 FROM reports WHERE status IN ('queued','running') LIMIT 1").fetchone():
                    self.json_reply({"error": "A portfolio backtest is already running"}, 409)
                    return
                store.db.execute("INSERT INTO reports VALUES (?,?,?,?)",
                                 (report_id, now, "queued", dump({"request": request})))
            self.json_reply({"id": report_id, "status": "queued"}, 202)
        else:
            self.json_reply({"error": "Long Only endpoint not found"}, 404)


def notify(message):
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        if address.startswith("@"):
            address = "\0" + address[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(address)
            sock.sendall(message.encode())


class LogFormat(logging.Formatter):
    def format(self, record):
        fields = {key: getattr(record, key) for key in ("detail", "symbol", "job", "action", "reason")
                  if hasattr(record, key)}
        if record.exc_info:
            fields["traceback"] = self.formatException(record.exc_info)
        return dump({"level": record.levelname, "component": record.name, "event": record.getMessage(), **fields})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8050)
    parser.add_argument("--database", default=os.environ.get("CRYPTOAPP_LONG_ONLY_DB", "data/long-only.sqlite3"))
    parser.add_argument("--web", default="web")
    options = parser.parse_args()
    # Startup can restore an existing running session and begin data collection.
    if os.environ.get("CRYPTOAPP_LONG_ONLY_ENABLED") != "yes":
        parser.error("Long Only is disabled by default")
    handler = logging.StreamHandler()
    handler.setFormatter(LogFormat())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    operators = {value.strip().casefold() for value in os.environ.get("CRYPTOAPP_LONG_ONLY_OPERATORS", "").split(",")
                 if value.strip()}
    origin = os.environ.get("CRYPTOAPP_LONG_ONLY_ORIGIN", DEFAULT_ORIGIN)
    database = Path(options.database).resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)
    with (database.parent / (database.name + ".worker.lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A Long Only worker already owns this database")
        store = Store(database)
        store.migrate()
        with store.transaction():
            Portfolio(store).initialize(time.time())
        store.db.close()
        stop = Event()
        failed = Event()
        http = ThreadingHTTPServer(("127.0.0.1", options.port), partial(
            Handler, db_path=database, origin=origin, operators=operators, directory=options.web))
        http.timeout = 1

        def run_worker():
            try:
                store = Store(database)
                try:
                    Worker(store, stop).run()
                finally:
                    store.db.close()
            except Exception:
                LOG.exception("strategy_worker_failed")
                failed.set()
                stop.set()

        def run_research():
            try:
                run_jobs(database, stop)
            except Exception:
                LOG.exception("research_worker_failed")
                failed.set()
                stop.set()

        def terminate(*_):
            stop.set()

        signal.signal(signal.SIGTERM, terminate)
        signal.signal(signal.SIGINT, terminate)
        workers = [Thread(target=run_worker, name="long-only-worker", daemon=True),
                   Thread(target=run_research, name="long-only-research", daemon=True)]
        for worker in workers:
            worker.start()
        notify("READY=1")
        LOG.info("terminal_started")
        watchdog_at = 0
        with http, closing(Store(database).db) as watch_db:
            while not stop.is_set():
                http.handle_request()
                now = time.time()
                if now >= watchdog_at:
                    watchdog_at = now + 5
                    row = watch_db.execute("SELECT data FROM settings WHERE key='health'").fetchone()
                    if row and now - load(row[0]).get("heartbeat", 0) <= 20:
                        notify("WATCHDOG=1")
        for worker in workers:
            worker.join(timeout=4)
        if failed.is_set():
            raise SystemExit(1)


if __name__ == "__main__":
    main()
