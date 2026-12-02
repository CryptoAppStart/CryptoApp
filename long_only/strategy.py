"""Signal, execution and risk calculations shared by live and research."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

CANDLE_SECONDS = 180
WARMUP = 120
SIGNAL_SECONDS = 30
STARTING_CAPITAL = 100_000
INITIAL_MARGIN = 400
LEVERAGE = 20
MAX_POSITIONS = 10

DEFAULT_CONFIG = {
    "max_level": 7,
    "drawdown_limit": 0.25,
    "maker_fee_override": None,
    "taker_fee_override": None,
    "gst": 0.18,
    "funding_risk_rate": 0.0005,
    "stop_slippage_bps": 10,
    "backtest_spread_bps": 5,
    "backtest_impact_bps": 10,
    "backtest_participation": 0.05,
}


def configure(config, updates):
    ranges = {
        "max_level": (0, 20), "drawdown_limit": (0.01, 1),
        "maker_fee_override": (0, 0.02), "taker_fee_override": (0, 0.02),
        "gst": (0, 1), "funding_risk_rate": (0, 0.05), "stop_slippage_bps": (0, 300),
        "backtest_spread_bps": (0, 300), "backtest_impact_bps": (0, 300),
        "backtest_participation": (0.001, 0.25),
    }
    for key, value in updates.items():
        if key not in ranges:
            raise ValueError(f"Unknown configuration field: {key}")
        if value is None and key.endswith("_override"):
            continue
        low, high = ranges[key]
        if (type(value) not in (int, float) or not isfinite(value) or not low <= value <= high
                or (key == "max_level" and type(value) is not int)):
            raise ValueError(f"Invalid configuration field: {key}")
    return {**config, **updates}


@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0

    def __post_init__(self):
        numbers = (self.open, self.high, self.low, self.close, self.volume)
        if (self.time < 0 or self.time % CANDLE_SECONDS or not all(map(isfinite, numbers))
                or not 0 < self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high
                or self.volume < 0):
            raise ValueError("Invalid 3-minute candle")


def indicator(previous, candle):
    """Wilder ATR and recursively smoothed EMAs with a common warm-up."""
    if not previous or candle.time != previous["time"] + CANDLE_SECONDS:
        return {
            "time": candle.time, "close": candle.close, "count": 1,
            "fast": candle.close, "slow": candle.close, "trend": candle.close,
            "atr": candle.high - candle.low, "signal": False,
        }
    true_range = max(candle.high - candle.low, abs(candle.high - previous["close"]),
                     abs(candle.low - previous["close"]))
    count = previous["count"] + 1
    periods = {"fast": 7, "slow": 12, "trend": 30}
    values = {key: previous[key] + (candle.close - previous[key]) * 2 / (period + 1)
              for key, period in periods.items()}
    return {
        **values, "time": candle.time, "close": candle.close, "count": count,
        "atr": previous["atr"] + (true_range - previous["atr"]) / min(14, count),
        "signal": (previous["count"] >= WARMUP and previous["fast"] <= previous["slow"]
                   and values["fast"] > values["slow"] and candle.close > values["trend"]),
    }


def margin_for(level):
    return INITIAL_MARGIN * 2 ** level


def money(value):
    return float(round(Decimal(str(value)), 2))


def fees(notional, taker_rate, gst_rate):
    fee = money(notional * taker_rate)
    return fee, money(fee * gst_rate)


def execution(levels, quantity):
    """Walk the visible executable book. Return the volume-weighted price."""
    if quantity <= 0:
        return None
    remaining = quantity
    value = 0
    for price, size in levels:
        taken = min(size, remaining)
        value += price * taken
        remaining -= taken
        if remaining <= 1e-9:
            return value / quantity
    return None


def size_entry(product, asks, bids, atr, margin, config, funding_rate):
    if not asks or not bids or not isfinite(atr) or atr <= 0:
        return None, "Missing executable depth or ATR"
    if not product["eligible"]:
        return None, "Instrument is unavailable or exceeds leverage limits"
    unit = product["multiplier"] * product["fx"]
    best_ask, best_bid = asks[0][0], bids[0][0]
    if best_bid > best_ask:
        return None, "Crossed order book"
    lot = Decimal(str(product["lot"]))
    target = margin * LEVERAGE
    count = int(Decimal(str(target)) / (Decimal(str(best_ask * unit)) * lot))
    count = min(count, int(Decimal(str(product["max_quantity"])) / lot))
    # Depth may make the best-ask sizing too large. Find the largest valid lot count.
    low, high = 1, count
    fill = quantity = 0
    while low <= high:
        middle = (low + high) // 2
        size = float(middle * lot)
        price = execution(asks, size)
        if price is not None and price * size * unit <= target:
            low = middle + 1
            fill, quantity = price, size
        else:
            high = middle - 1
    if quantity < product["minimum"]:
        return None, "Below exchange minimum quantity or missing liquidity"

    distance = 2 * atr
    stop = fill - distance
    units = quantity * unit
    notional = fill * units
    fee_rate = config["taker_fee_override"]
    if fee_rate is None:
        fee_rate = product["taker"]
    span = max(0, (best_ask - best_bid) / 2)
    exit_fill = stop - max(span, stop * config["stop_slippage_bps"] / 10_000)
    margin_value = notional if product.get("max_leverage_notional", 0) <= 0 else max(
        0, notional - product["max_leverage_notional"] * product["fx"])
    scaling_initial = product.get("initial_scaling", 0) * margin_value / product["fx"]
    scaling_maintenance = product.get("maintenance_scaling", 0) * margin_value / product["fx"]
    initial_pct = product["initial"] + scaling_initial
    maintenance_pct = product["maintenance"] + scaling_maintenance
    if initial_pct > 1 / LEVERAGE or notional > product.get("notional_limit", float("inf")) * product["fx"]:
        return None, "Instrument notional exceeds exchange leverage limits"

    entry_fee, entry_gst = fees(notional, fee_rate, config["gst"])
    exit_fee, exit_gst = fees(max(0, exit_fill) * units, fee_rate, config["gst"])
    estimated_funding = notional * max(config["funding_risk_rate"], funding_rate or 0)
    planned_loss = (fill - exit_fill) * units + entry_fee + entry_gst + exit_fee + exit_gst + estimated_funding
    safety_rate = maintenance_pct + fee_rate * (1 + config["gst"]) + product.get("liquidation_penalty", 0)
    liquidation = (fill - (margin - entry_fee - entry_gst - estimated_funding) / units) / (1 - safety_rate)
    if exit_fill <= max(0, liquidation):
        return None, "ATR stop exposes the position to liquidation risk"
    if planned_loss > margin:
        return None, "Estimated stop loss and costs exceed allocated margin"
    return {
        "entry_price": fill, "quantity": quantity, "margin": margin, "leverage": LEVERAGE,
        "units_inr": units, "notional": notional, "entry_atr": atr, "distance": distance,
        "initial_stop": stop, "stop": stop, "entry_fee": entry_fee, "entry_gst": entry_gst,
        "entry_slippage": money((fill - (best_ask + best_bid) / 2) * units),
        "taker_rate": fee_rate, "gst_rate": config["gst"], "planned_loss": money(planned_loss),
        "liquidation": max(0, liquidation),
    }, None
