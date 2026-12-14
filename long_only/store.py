"""SQLite storage on the Lightsail persistent volume."""

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .strategy import DEFAULT_CONFIG

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, started REAL NOT NULL, ended REAL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (symbol TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trades (
    sequence INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, session TEXT NOT NULL,
    symbol TEXT NOT NULL, exited REAL NOT NULL, data TEXT NOT NULL,
    FOREIGN KEY(session) REFERENCES sessions(id)
);
CREATE INDEX IF NOT EXISTS trades_session ON trades(session, sequence);
CREATE TABLE IF NOT EXISTS funding (
    trade TEXT NOT NULL, session TEXT NOT NULL, symbol TEXT NOT NULL,
    due INTEGER NOT NULL, amount REAL, confirmed REAL, data TEXT NOT NULL,
    PRIMARY KEY(trade, due), FOREIGN KEY(session) REFERENCES sessions(id)
);
CREATE INDEX IF NOT EXISTS funding_pending ON funding(symbol, due) WHERE confirmed IS NULL;
CREATE TABLE IF NOT EXISTS funding_adjustments (
    trade TEXT NOT NULL, due INTEGER NOT NULL, confirmed REAL NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY(trade, due), FOREIGN KEY(trade, due) REFERENCES funding(trade, due)
);
CREATE TABLE IF NOT EXISTS equity (
    session TEXT NOT NULL, time REAL NOT NULL, value REAL NOT NULL, drawdown REAL NOT NULL,
    PRIMARY KEY(session, time), FOREIGN KEY(session) REFERENCES sessions(id)
);
CREATE TABLE IF NOT EXISTS markets (symbol TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candles (
    symbol TEXT NOT NULL, time INTEGER NOT NULL, open REAL NOT NULL,
    high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL,
    PRIMARY KEY(symbol,time)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS scanner (symbol TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS signals (
    session TEXT NOT NULL, symbol TEXT NOT NULL, candle INTEGER NOT NULL,
    status TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(session,symbol,candle),
    FOREIGN KEY(session) REFERENCES sessions(id)
);
CREATE INDEX IF NOT EXISTS signals_pending ON signals(session,symbol) WHERE status = 'pending';
CREATE TABLE IF NOT EXISTS commands (
    id TEXT PRIMARY KEY, session TEXT NOT NULL, submitted REAL NOT NULL,
    action TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_flatten_command ON commands((1))
    WHERE status IN ('pending','processing') AND action IN ('restart','emergency');
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY, submitted REAL NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL
);
"""


def dump(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def load(value):
    return json.loads(value)


class Store:
    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        # Both applications used user_version=1. Check identity before any schema writes.
        columns = tuple(row[1] for row in self.db.execute("PRAGMA table_info(candles)"))
        if columns and columns != ('symbol', 'time', 'open', 'high', 'low', 'close', 'volume'):
            self.db.close()
            raise RuntimeError("incompatible candle database")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")

    def migrate(self):
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            raise RuntimeError("Long Only database schema is newer than this application")
        if version == 0:
            self.db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nPRAGMA user_version=1;\nCOMMIT;")

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def setting(self, key, default=None):
        row = self.db.execute("SELECT data FROM settings WHERE key=?", (key,)).fetchone()
        return load(row[0]) if row else default

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, dump(value)))

    def config(self):
        return {**DEFAULT_CONFIG, **self.setting("config", {})}

    def json_rows(self, sql, parameters=()):
        return [load(row["data"]) for row in self.db.execute(sql, parameters)]

    def json_row(self, sql, parameters=()):
        row = self.db.execute(sql, parameters).fetchone()
        return load(row["data"]) if row else None

    def heartbeat(self, now=None):
        now = time.time() if now is None else now
        health = self.setting("health", {})
        health.update(heartbeat=now, database_updated=now)
        self.put("health", health)


def closed_positions(store, session):
    return store.json_rows("SELECT data FROM trades WHERE session=? ORDER BY sequence", (session,))


def funding_summary(store, session, trade=None):
    sql = """
        SELECT COALESCE(SUM(CASE WHEN confirmed IS NOT NULL THEN amount END),0),
               COALESCE(SUM(CASE WHEN confirmed IS NULL THEN json_extract(data,'$.estimate') END),0),
               COUNT(CASE WHEN confirmed IS NULL THEN 1 END)
        FROM funding WHERE session=?
    """
    parameters = (session,)
    if trade is not None:
        sql += " AND trade=?"
        parameters += (trade,)
    confirmed, pending, unresolved = store.db.execute(sql, parameters).fetchone()
    return dict(confirmed_funding=confirmed, pending_funding=pending, unresolved_funding=unresolved)
