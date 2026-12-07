export const REST = "https://api.india.delta.exchange/v2";
export const WSS = "wss://socket.india.delta.exchange";
export const DAY = 86400;
export const SECONDS = Object.freeze({
  "1m": 60, "3m": 180, "5m": 300, "10m": 600, "15m": 900, "30m": 1800,
  "1h": 3600, "75m": 4500, "2h": 7200, "4h": 14400, "6h": 21600, "1d": DAY, "1w": 7 * DAY,
});
export const MONTH = "1M";
export const sourceResolution = (resolution) => resolution === MONTH ? "1d" : ["10m", "75m"].includes(resolution) ? "5m" : resolution;
export const CATEGORIES = [
  ["crypto", "Crypto Futures"], ["commodity", "Commodity Futures"],
  ["btc", "BTC Options"], ["eth", "ETH Options"], ["gold", "Gold Options"],
  ["other", "Other Options"],
];
const FUTURES = new Set(["perpetual_futures", "futures"]);
const OPTION_TYPES = { call_options: "Call", put_options: "Put", move_options: "MOVE" };
const GOLD = /\bgold\b|\bxaut\b|\bpaxg\b|\bxau\b/i;
const COMMODITY = /\b(silver|oil|natural gas|copper|platinum|palladium|wheat|corn|commodity|commodities)\b/i;

export function instruments(products, now = Date.now()) {
  const result = new Map();
  for (const product of products) {
    const { symbol, state, contract_type: type, underlying_asset: asset, settlement_time: settlement } = product;
    if (!symbol || !asset?.symbol || state !== "live" || (settlement && Date.parse(settlement) <= now)) continue;
    const side = Object.hasOwn(OPTION_TYPES, type) ? OPTION_TYPES[type] : null;
    if (!side && !FUTURES.has(type)) continue;
    const metadata = [asset.symbol, asset.name, ...(product.ui_config?.tags ?? [])].join(" ");
    const gold = GOLD.test(metadata);
    const category = side
      ? ({ BTC: "btc", ETH: "eth" }[asset.symbol] ?? (gold ? "gold" : "other"))
      : (gold || COMMODITY.test(metadata) ? "commodity" : "crypto");
    result.set(symbol, {
      symbol, category, side, underlying: asset.symbol, name: asset.name || asset.symbol,
      priority: asset.sort_priority ?? Infinity, expiry: settlement?.slice(0, 10) ?? "",
      settlement, launch: Date.parse(product.launch_time) / 1000, strike: product.strike_price ?? "", quote: product.quoting_asset?.symbol ?? "",
      tick: numeric(product.tick_size), status: product.trading_status,
    });
  }
  return [...result.values()].sort((a, b) =>
    a.priority - b.priority || a.name.localeCompare(b.name) || a.expiry.localeCompare(b.expiry) ||
    Number(a.strike) - Number(b.strike) || a.symbol.localeCompare(b.symbol));
}

export async function request(path, params, signal) {
  const response = await fetch(`${REST}/${path}?${new URLSearchParams(params)}`, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  });
  if (!response.ok) throw new Error(`Delta Exchange HTTP ${response.status}`);
  const data = await response.json();
  if (!data.success) throw new Error("Delta Exchange rejected the request");
  return data;
}

export async function discover(signal) {
  const products = [];
  const cursors = new Set();
  let after;
  do {
    const page = await request("products", { states: "live", page_size: 1000, ...(after ? { after } : {}) }, signal);
    products.push(...page.result);
    after = page.meta?.after;
    if (after && cursors.has(after)) throw new Error("Delta Exchange repeated a catalogue cursor");
    cursors.add(after);
  } while (after);
  return instruments(products);
}

export function numeric(value) {
  return value == null || value === "" || !Number.isFinite(Number(value)) ? null : Number(value);
}

export function candle(row, live = false) {
  const time = live ? Math.round(Number(row.candle_start_time) / 1e6) : Number(row.time);
  const { open, high, low, close, volume } = Object.fromEntries(
    ["open", "high", "low", "close", "volume"].map((field) => [field, numeric(row[field])]));
  if (!Number.isSafeInteger(time) || time <= 0 || [open, high, low, close].includes(null) ||
      high < Math.max(open, close) || low > Math.min(open, close)) return null;
  return { time, open, high, low, close, volume: volume >= 0 ? volume : null,
    version: live ? Number(row.last_updated ?? row.timestamp) || 0 : 0 };
}

// Delta daily bars open at UTC midnight. Calculate calendar buckets before shifting to IST.
export function monthStart(time) {
  const date = new Date(time * 1000);
  return Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), 1) / 1000;
}

export function aggregateMonths(rows) {
  const months = new Map();
  for (const row of rows) {
    const time = monthStart(row.time);
    const bar = months.get(time);
    if (!bar) months.set(time, { ...row, time });
    else {
      bar.high = Math.max(bar.high, row.high);
      bar.low = Math.min(bar.low, row.low);
      bar.close = row.close;
      bar.volume = bar.volume === null || row.volume === null ? null : bar.volume + row.volume;
    }
  }
  return [...months.values()];
}

export function mergeCandles(existing, incoming, requestStarted = Infinity) {
  for (const row of incoming) {
    const old = existing.get(row.time);
    if (!old || (row.version ? row.version > old.version : old.version < requestStarted)) {
      // Keep the live watermark when REST reconciles a candle.
      existing.set(row.time, row.version || !old?.version ? row : { ...row, version: old.version });
    }
  }
}

export function matches(contract, query, filters, quote) {
  const terms = [contract.symbol, contract.name, contract.underlying].join(" ").toLowerCase();
  return query.trim().toLowerCase().split(/\s+/).every((term) => terms.includes(term)) &&
    (!filters.underlying || contract.underlying === filters.underlying) &&
    (!filters.expiry || contract.expiry === filters.expiry) &&
    (!filters.strike || contract.strike === filters.strike) &&
    (!filters.side || contract.side === filters.side) &&
    (filters.min === null || (quote?.price != null && quote.price >= filters.min)) &&
    (filters.max === null || (quote?.price != null && quote.price <= filters.max));
}
