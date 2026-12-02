"""Read-only Delta Exchange India market data."""

import json
import logging
import math
import time
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import websocket

from .strategy import CANDLE_SECONDS, LEVERAGE, Candle

REST = "https://api.india.delta.exchange"
WS = "wss://socket.india.delta.exchange"
LOG = logging.getLogger(__name__)


def number(value, default=0):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (ValueError, TypeError):
        return default


def timestamp(value):
    return number(value) / 1_000_000


class Delta:
    def get(self, path, **parameters):
        request = Request(REST + "/v2/" + path + "?" + urlencode(parameters),
                          headers={"User-Agent": "CryptoApp-Paper/1.0", "Accept": "application/json"})
        with urlopen(request, timeout=8) as response:
            envelope = json.load(response)
        if not envelope.get("success"):
            raise ConnectionError(f"Delta returned an error for {path.split('/')[0]}")
        return envelope

    def markets(self):
        raw_settings = self.get("settings")["result"]
        fx = number(raw_settings.get("fiat_to_usd", {}).get("asset_to_fiat_value"))
        if fx <= 0 or str(raw_settings.get("under_maintenance", "")).lower() == "true":
            raise ConnectionError("Delta settlement conversion is unavailable or exchange is in maintenance")
        result = {}
        parameters = {"contract_types": "perpetual_futures,futures", "states": "live"}
        while True:
            page = self.get("products", **parameters)
            for raw in page["result"]:
                specs = raw.get("product_specs") or {}
                tags = {str(tag).lower() for tag in specs.get("tags", [])}
                if tags & {"xstock", "metal", "forex", "commodity", "equities", "stocks", "etf"}:
                    continue
                product = self.product(raw, fx)
                result[product["symbol"]] = product
            cursor = (page.get("meta") or {}).get("after")
            if not cursor:
                break
            if cursor == parameters.get("after"):
                raise ConnectionError("Delta repeated a product catalog cursor")
            parameters["after"] = cursor
        if not result:
            raise ConnectionError("Delta returned an empty futures catalog")
        return result

    @staticmethod
    def product(raw, fx):
        specs = raw.get("product_specs") or {}
        initial = number(raw.get("initial_margin"), 100) / 100
        maintenance = number(raw.get("maintenance_margin"), 100) / 100
        settlement = (raw.get("settling_asset") or {}).get("symbol")
        interval = int(number(specs.get("rate_exchange_interval"))) if raw["contract_type"] == "perpetual_futures" else 0
        lot = number(raw.get("lot_size", specs.get("lot_size")), 1)
        minimum = number(raw.get("min_order_size", specs.get("min_order_size")), lot)
        max_quantity = number(raw.get("position_size_limit"))
        multiplier = number(raw.get("contract_value"))
        eligible = (
            raw.get("state") == "live" and raw.get("trading_status") == "operational"
            and raw.get("notional_type") == "vanilla" and not raw.get("is_quanto")
            and settlement in ("USD", "INR") and (raw.get("quoting_asset") or {}).get("symbol") == settlement
            and raw.get("contract_unit_currency") == (raw.get("underlying_asset") or {}).get("symbol")
            and 0 <= maintenance <= initial <= 1 / LEVERAGE
            and 0 < lot <= minimum <= max_quantity and multiplier > 0
            and not specs.get("only_reduce_only_orders_allowed")
            and (raw["contract_type"] != "perpetual_futures" or interval >= 300)
        )
        return {
            "symbol": raw["symbol"], "contract_type": raw["contract_type"], "eligible": eligible,
            "settlement": settlement, "multiplier": multiplier, "fx": fx if settlement == "USD" else 1,
            "lot": lot, "minimum": minimum, "max_quantity": max_quantity,
            "initial": initial, "maintenance": maintenance,
            "initial_scaling": number(raw.get("initial_margin_scaling_factor")) / 100,
            "maintenance_scaling": number(raw.get("maintenance_margin_scaling_factor")) / 100,
            "max_leverage_notional": number(raw.get("max_leverage_notional")),
            "notional_limit": number(raw.get("position_notional_limit")) or 1e12,
            "liquidation_penalty": number(specs.get("isolated_liq_penalty_factor")),
            "maker": number(raw.get("maker_commission_rate"), 0.0002),
            "taker": number(raw.get("taker_commission_rate"), 0.0005),
            "funding_interval": interval, "funding_anchor": 0,
            "launch": raw.get("launch_time"), "settlement_time": raw.get("settlement_time"),
        }

    def series(self, symbol, start, end, resolution="3m", step=CANDLE_SECONDS):
        """Fetch closed-time ranges in pages smaller than Delta's documented limit."""
        cursor = int(start)
        while cursor < end:
            last = min(int(end), cursor + 1_900 * step)
            rows = self.get("history/candles", symbol=symbol, resolution=resolution,
                            start=cursor, end=last - 1)["result"]
            yield from sorted((r for r in rows if cursor <= r["time"] < last), key=lambda r: r["time"])
            cursor = last

    def candles(self, symbol, start, end):
        return [Candle(int(row["time"]), number(row["open"]), number(row["high"]),
                       number(row["low"]), number(row["close"]), number(row.get("volume")))
                for row in self.series(symbol, start, end)]

    def funding_history(self, symbol, times, now):
        """Only use published settled history, never the live predicted rate."""
        closed = int(now) // CANDLE_SECONDS * CANDLE_SECONDS
        times = {due for due in times if due + CANDLE_SECONDS <= closed and due % CANDLE_SECONDS == 0}
        if not times:
            return {}
        start, end = min(times), max(times) + CANDLE_SECONDS
        rates = {int(row["time"]): number(row.get("close"), None)
                 for row in self.series("FUNDING:" + symbol, start - 172800, end)
                 if row["time"] in times and row.get("open") == row.get("close")}
        marks = {int(row["time"]): number(row.get("open"))
                 for row in self.series("MARK:" + symbol, start, end) if row["time"] in times}
        # Public funding is expressed in percentage points (0.01 means 0.01%).
        return {due: (rate / 100, marks[due]) for due, rate in rates.items()
                if rate is not None and abs(rate) <= 5 and marks.get(due, 0) > 0}

    def book(self, symbol):
        raw = self.get("l2orderbook/" + quote(symbol, safe=""), depth=100)["result"]
        bids, asks = [], []
        for key, levels in (("buy", bids), ("sell", asks)):
            for row in raw.get(key, []):
                price = number(row.get("price", row.get("limit_price")))
                size = number(row.get("size"))
                if price > 0 and size > 0:
                    levels.append((price, size))
        bids.sort(reverse=True)
        asks.sort()
        return timestamp(raw.get("last_updated_at", raw.get("timestamp"))), bids, asks

    def stream(self, symbols):
        ws = websocket.create_connection(WS, timeout=5)
        try:
            ws.send(json.dumps({"type": "enable_heartbeat"}))
            names = (("mark_price", ["MARK:" + symbol for symbol in symbols]),
                     ("candlestick_3m", symbols), ("funding_rate", symbols))
            for name, values in names:
                ws.send(json.dumps({"type": "subscribe", "payload": {
                    "channels": [{"name": name, "symbols": values}],
                }}))
            received = time.monotonic()
            yield {"type": "connected"}
            while True:
                try:
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    if time.monotonic() - received > 35:
                        raise ConnectionError("Delta WebSocket heartbeat timed out")
                    continue
                received = time.monotonic()
                if not raw:
                    raise ConnectionError("Delta closed the WebSocket")
                event = json.loads(raw)
                if event.get("type") == "subscriptions" and any(
                        item.get("error") for item in event.get("channels", [])):
                    raise ConnectionError("Delta rejected a market-data subscription")
                yield event
        finally:
            ws.close()
