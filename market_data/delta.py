"""Public Delta Exchange India transport. No account or order interfaces."""

import json
import math
import re
import time
from datetime import datetime
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from websockets.sync.client import connect

from .store import PAGE, Candle

REST = "https://api.india.delta.exchange/v2/"
WS = "wss://public-socket.india.delta.exchange"
CHANNEL = "candlestick_1m"
DEFAULT = "BTCUSD,ETHUSD,SOLUSD,XRPUSD"


def universe(value=DEFAULT):
    symbols = tuple(s.strip().upper() for s in value.split(","))
    if not (
        1 <= len(symbols) <= 4
        and len(set(symbols)) == len(symbols)
        and all(re.fullmatch("[A-Z0-9]{2,32}", s) for s in symbols)
    ):
        raise ValueError("specify one to four distinct perpetual symbols")
    return symbols


def candle(t, values):
    if any(isinstance(v, bool) or v is None for v in values):
        raise ValueError("missing or invalid OHLCV")
    return Candle(t, *map(float, values))


class RateLimited(Exception):
    def __init__(self, delay):
        self.delay = delay


class Delta:
    def __init__(self):
        self.next_request = 0.0

    def get(self, route, **params):
        wait = self.next_request - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.next_request = time.monotonic() + 0.35
        request = Request(
            REST + route + "?" + urlencode(params),
            headers={"User-Agent": "CryptoApp-MarketData/1.0"},
        )
        try:
            with urlopen(request, timeout=8) as response:
                payload = response.read(2_500_001)
        except HTTPError as exc:
            if exc.code == 429:
                ms = exc.headers.get("X-RATE-LIMIT-RESET", "")
                raise RateLimited(max(1, int(ms) / 1000) if ms.isdigit() else 300) from exc
            raise
        if len(payload) > 2_500_000:
            raise ValueError("oversize response")
        data = json.loads(payload)
        if data.get("success") is not True or not isinstance(data["result"], list):
            raise ValueError("invalid Delta response")
        return data

    def discover(self, requested):
        """Keep only live operational linear perpetuals in the explicit allowlist."""
        eligible = {}
        seen = set()
        params = {"contract_types": "perpetual_futures", "states": "live", "page_size": 100}
        for _ in range(40):
            page = self.get("products", **params)
            for item in page["result"]:
                s = item["symbol"]
                if (
                    s in requested
                    and item["contract_type"] == "perpetual_futures"
                    and item["state"] == "live"
                    and item["trading_status"] == "operational"
                    and item.get("notional_type") == "vanilla"
                    and not item.get("is_quanto")
                ):
                    date = item.get("launch_time")
                    eligible[s] = (
                        math.ceil(datetime.fromisoformat(date.replace("Z", "+00:00")).timestamp())
                        if date
                        else 0
                    )
            cursor = (page.get("meta") or {}).get("after")
            if not cursor:
                return eligible
            if cursor in seen:
                raise ValueError("stalled catalog")
            seen.add(cursor)
            params["after"] = cursor
        raise ValueError("catalog exceeds safety cap")

    def history(self, symbol, start, end):
        if start % 60 or end % 60 or not 0 < end - start <= PAGE:
            raise ValueError("invalid 1m page")
        data = self.get("history/candles", symbol=symbol, resolution="1m", start=start, end=end - 1)
        bars = {}
        for row in data["result"]:
            t = row["time"]
            if start <= t < end:
                bar = candle(t, [row[k] for k in ("open", "high", "low", "close", "volume")])
                if bars.setdefault(t, bar) != bar:
                    raise ValueError("conflicting REST duplicates")
        return [bars[t] for t in sorted(bars)]


def stream(symbols, stop):
    """One connection per universe, with bounded frame size and heartbeat timeout."""
    with connect(
        WS,
        open_timeout=8,
        close_timeout=2,
        ping_interval=15,
        ping_timeout=15,
        max_size=65536,
        max_queue=16,
        compression=None,
    ) as ws:
        ws.send(json.dumps({"type": "enable_heartbeat"}))
        ws.send(
            json.dumps(
                {
                    "type": "subscribe",
                    "payload": {"channels": [{"name": CHANNEL, "symbols": list(symbols)}]},
                }
            )
        )
        ack = False
        started = last = time.monotonic()
        last_bar = dict.fromkeys(symbols, started)
        while not stop.is_set():
            now = time.monotonic()
            # Heartbeats alone cannot prove that the candle subscriptions work.
            if now - min(last_bar.values()) > 180:
                raise TimeoutError("silent candle subscription")
            if now - last > 35 or (not ack and now - started > 15):
                raise TimeoutError("feed timeout")
            try:
                message = json.loads(ws.recv(timeout=1))
            except TimeoutError:
                continue
            last = time.monotonic()
            kind = message.get("type")
            if kind == "subscriptions":
                channels = message.get("channels", [])
                ack = any(
                    ch.get("name") == CHANNEL
                    and not ch.get("error")
                    and set(ch.get("symbols", [])) == set(symbols)
                    for ch in channels
                )
                if not ack:
                    raise ConnectionError("subscription rejected")
                yield None
            elif kind == "error":
                raise RateLimited(300) if "429" in str(message) else ConnectionError("feed error")
            elif kind == CHANNEL and ack and message.get("sy") in symbols:
                stamp = message["ts"]
                start = message.get("cst", stamp // 60_000_000 * 60_000_000)
                if (
                    message.get("res") != "1m"
                    or start % 60_000_000
                    or not start <= stamp < start + 60_000_000
                ):
                    raise ValueError("unexpected candle timestamp")
                bar = candle(start // 1_000_000, [message[k] for k in "ohlcv"])
                last_bar[message["sy"]] = last
                yield message["sy"], stamp, bar
