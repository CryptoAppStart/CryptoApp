import assert from "node:assert/strict";
import test from "node:test";
import {
  aggregateMonths, candle, discover, instruments, matches, mergeCandles, sourceResolution,
} from "../web/market-data.mjs";

const product = (symbol, asset, name, type, settlement = null) => ({
  symbol, contract_type: type, state: "live", underlying_asset: { symbol: asset, name },
  settlement_time: settlement, strike_price: "4000", tick_size: "0.01", quoting_asset: { symbol: "USD" },
});
const now = Date.parse("2026-12-06T12:00:00Z");

test("catalogue uses contract metadata, removes expired instruments and deduplicates symbols", () => {
  const btc = product("bitcoin future", "BTC", "Bitcoin", "perpetual_futures");
  const gold = product("gold future", "XAUT", "Tether Gold Token", "futures");
  const records = [
    btc, btc, gold,
    product("btc option", "BTC", "Bitcoin", "call_options"),
    product("eth option", "ETH", "Ethereum", "put_options"),
    product("gold option", "XAUT", "Tether Gold", "call_options"),
    product("another option", "SOL", "Solana", "call_options"),
    product("expires now", "BTC", "Bitcoin", "put_options", "2026-12-06T12:00:00Z"),
    product("spot", "BTC", "Bitcoin", "spot"),
    { ...gold, symbol: "closed", state: "settled" },
  ];
  assert.deepEqual(new Set(instruments(records, now).map((item) => item.category)),
    new Set(["crypto", "commodity", "btc", "eth", "gold", "other"]));
  assert.equal(instruments(records, now).length, 6);
});

test("catalogue discovery follows cursors and picks up new listings on refresh", async (t) => {
  const first = product("one", "BTC", "Bitcoin", "perpetual_futures");
  const second = product("two", "ETH", "Ethereum", "perpetual_futures");
  const third = product("three", "XAUT", "Tether Gold", "call_options");
  let revision = 0;
  t.mock.method(globalThis, "fetch", async (url) => {
    const after = new URL(url).searchParams.get("after");
    const result = after ? [revision ? third : second] : [first];
    return Response.json({ success: true, result, meta: { after: after ? null : "next" } });
  });
  assert.deepEqual(new Set((await discover()).map(({ symbol }) => symbol)), new Set(["one", "two"]));
  revision++;
  assert.deepEqual(new Set((await discover()).map(({ symbol }) => symbol)), new Set(["one", "three"]));
});

test("option filters operate independently and missing prices do not pass premium filters", () => {
  const [item] = instruments([product("C-XAUT-4000", "XAUT", "Tether Gold", "call_options", "2026-12-09T12:00:00Z")], now);
  const filters = { underlying: "XAUT", expiry: "2026-12-09", strike: "4000", side: "Call", min: 2, max: 4 };
  assert.equal(matches(item, "gold xaut", filters, { price: 3 }), true);
  assert.equal(matches(item, "gold", filters, undefined), false);
  for (const [key, value] of Object.entries({ underlying: "ETH", expiry: "2026-12-10", strike: "5000", side: "Put", min: 4, max: 2 })) {
    assert.equal(matches(item, "gold", { ...filters, [key]: value }, { price: 3 }), false);
  }
});

const day = (date, open, high, low, close, volume) =>
  candle({ time: Date.parse(date) / 1000, open, high, low, close, volume });

test("monthly bars respect leap days, UTC boundaries and missing volume", () => {
  const rows = [
    day("2024-02-01", 4, 8, 3, 6, 2),
    day("2024-02-29", 7, 9, 2, 8, 5),
    day("2024-03-02", 5, 7, 5, 6, null),
    day("2024-03-05", 9, 10, 3, 4, 1),
  ];
  const [feb, mar] = aggregateMonths(rows);
  assert.equal(sourceResolution("1M"), "1d");
  assert.deepEqual(feb, { time: Date.parse("2024-02-01") / 1000, open: 4, high: 9, low: 2, close: 8, volume: 7, version: 0 });
  assert.equal(mar.time, Date.parse("2024-03-01") / 1000);
  assert.equal(mar.volume, null);
});

test("live duplicates, older updates and REST responses started before the live event cannot overwrite it", () => {
  const rest = day("2026-12-06", 2, 4, 1, 3, 10);
  const live = (version, close) => candle({
    candle_start_time: rest.time * 1e6, open: 2, high: 5, low: 1, close, volume: 11, last_updated: version,
  }, true);
  const map = new Map();
  mergeCandles(map, [rest, live(200, 4), live(200, 2), live(170, 3)]);
  mergeCandles(map, [rest], 150);
  assert.equal(map.size, 1);
  assert.equal(map.get(rest.time).close, 4);
  mergeCandles(map, [rest], 250);
  mergeCandles(map, [live(170, 2)]);
  assert.equal(map.get(rest.time).close, 3);
});
