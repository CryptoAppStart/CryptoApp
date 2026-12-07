import { MONTH, SECONDS, monthStart, sourceResolution } from "./market-data.mjs";

export const PRESETS = [0.05, 0.10, 0.25, 0.50, 1, 2, 3, 5];
export const DEFAULTS = {
  candle: {}, line: { color: "#356fe3", width: 2, markers: false, volume: true },
  heikin: { up: "#089981", down: "#f23645" },
  renko: { mode: "percent", size: 1, reversal: 2, up: "#089981", down: "#f23645",
    upStyle: "hollow", downStyle: "filled", border: true, provisional: false },
  pnf: { mode: "percent", size: 1, reversal: 3, up: "#089981", down: "#f23645" },
};
export const isGridChart = (type) => type === "renko" || type === "pnf";

export function candleEnd(time, resolution) {
  if (resolution !== MONTH) return time + SECONDS[resolution];
  const date = new Date(time * 1000);
  return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1) / 1000;
}

export function bucketStart(time, resolution) {
  return resolution === MONTH ? monthStart(time) : Math.floor(time / SECONDS[resolution]) * SECONDS[resolution];
}

export function aggregateTimeframe(rows, resolution) {
  const source = sourceResolution(resolution);
  if (source === resolution) return rows.map((row) => ({ ...row, lastSource: row.time }));
  const buckets = new Map();
  for (const row of rows) {
    const time = bucketStart(row.time, resolution);
    const bar = buckets.get(time);
    if (!bar) buckets.set(time, { ...row, time, lastSource: row.time });
    else {
      bar.high = Math.max(bar.high, row.high);
      bar.low = Math.min(bar.low, row.low);
      bar.close = row.close;
      bar.volume = bar.volume == null || row.volume == null ? null : bar.volume + row.volume;
      bar.lastSource = row.time;
    }
  }
  return [...buckets.values()];
}

export function closedInputs(rows, resolution, asOf) {
  const step = SECONDS[sourceResolution(resolution)];
  return aggregateTimeframe(rows, resolution).flatMap((bar) => {
    const end = candleEnd(bar.time, resolution);
    return end <= asOf && bar.lastSource + step === end && bar.close > 0 ? [[end, bar.close]] : [];
  });
}

export function heikinAshi(rows) {
  let previous;
  return rows.map((row) => {
    const close = (row.open + row.high + row.low + row.close) / 4;
    const open = previous ? (previous.open + previous.close) / 2 : (row.open + row.close) / 2;
    previous = { ...row, open, close, high: Math.max(row.high, open, close), low: Math.min(row.low, open, close) };
    return previous;
  });
}

export function grid(anchor, mode, size) {
  const logarithm = Math.log1p(size / 100);
  const price = (index) => mode === "percent" ? anchor * Math.exp(index * logarithm) : anchor + size * index;
  function crossed(value, direction) {
    const index = mode === "percent" ? Math.log(value / anchor) / logarithm : (value - anchor) / size;
    if (!Number.isSafeInteger(Math.round(index))) return null;
    // Snap at a computed boundary within a few machine ULPs, independently of display rounding.
    const nearest = Math.round(index), level = price(nearest);
    const exact = Math.abs(value - level) <= 8 * Number.EPSILON * Math.max(Math.abs(value), Math.abs(level));
    return exact ? nearest : direction > 0 ? Math.floor(index) : Math.ceil(index);
  }
  return { price, crossed };
}

const LIMIT = 1800;
const INPUT_LIMIT = 6000;
const seed = (anchor, time) => ({ anchor, time, level: 0, direction: 0, sequence: 0, items: [] });

function advance(state, input, math, type, reversal) {
  const [time, close] = input;
  if (time <= state.time || !(close > 0)) return;
  state.time = time;
  const up = math.crossed(close, 1), down = math.crossed(close, -1);
  const old = state.level;
  if (up === null || down === null) return;
  let direction = 0, endpoint, reversed = false;
  if (state.direction >= 0 && up > old) [direction, endpoint] = [1, up];
  else if (state.direction <= 0 && down < old) [direction, endpoint] = [-1, down];
  else if (state.direction === 1 && down <= old - reversal) [direction, endpoint, reversed] = [-1, down, true];
  else if (state.direction === -1 && up >= old + reversal) [direction, endpoint, reversed] = [1, up, true];
  if (!direction) return;
  const span = Math.abs(endpoint - old);
  if (type === "renko") {
    const skip = reversed ? reversal - 1 : 0;
    const count = span - skip;
    // Keep a bounded render tail even when a tiny fixed size crosses millions of levels.
    for (let i = Math.max(0, count - LIMIT); i < count; i++) {
      const from = old + (skip + i) * direction;
      state.items.push({ id: state.sequence + i + 1, from, to: from + direction, direction, time });
    }
    state.sequence += count;
  } else if (state.direction === direction) {
    const column = state.items.at(-1);
    column.to = endpoint;
    column.updated = time;
  } else {
    state.items.push({ id: ++state.sequence, from: old + direction, to: endpoint, direction, time, updated: time });
  }
  if (state.items.length > LIMIT) state.items.splice(0, state.items.length - LIMIT);
  state.level = endpoint;
  state.direction = direction;
}

function replay(base, inputs, math, type, reversal) {
  const state = { ...base, items: base.items.map((item) => ({ ...item })) };
  for (const input of inputs) advance(state, input, math, type, reversal);
  return state;
}

export function updateGrid(type, settings, saved, confirmed) {
  const first = confirmed[0];
  if (!saved && !first) return null;
  const anchor = saved?.anchor ?? first[1];
  const initial = saved?.initial ?? first[0];
  const math = grid(anchor, settings.mode, settings.size);
  const base = saved?.base ?? seed(anchor, initial - 1);
  const inputs = new Map(saved?.inputs ?? []);
  let changed = !saved;
  for (const [time, close] of confirmed) {
    if (time <= base.time || inputs.get(time) === close) continue;
    inputs.set(time, close);
    changed = true;
  }
  if (!changed && saved.state) return saved;
  const ordered = [...inputs].sort((a, b) => a[0] - b[0]);
  const trim = Math.max(0, ordered.length - INPUT_LIMIT);
  const nextBase = trim ? replay(base, ordered.slice(0, trim), math, type, settings.reversal) : base;
  const suffix = ordered.slice(trim);
  const state = replay(nextBase, suffix, math, type, settings.reversal);
  return { anchor, initial, base: nextBase, inputs: suffix, state };
}

// Earlier pages cannot retroactively change the seeded chart. Display them as a separate segment.
export function olderGrid(type, settings, saved, confirmed) {
  const older = confirmed.filter(([time]) => time < saved.initial);
  if (!older.length || saved.base.time >= saved.initial) return [];
  const math = grid(saved.anchor, settings.mode, settings.size);
  const old = math.crossed(older[0][1], 1);
  if (old === null) return [];
  const base = { ...seed(saved.anchor, older[0][0]), level: old };
  const { items } = replay(base, older.slice(1), math, type, settings.reversal);
  return items.map((item, index) => ({ ...item, id: index - items.length, historical: true }));
}

export function provisionalGrid(type, settings, saved, value, time) {
  if (!(value > 0)) return [];
  const math = grid(saved.anchor, settings.mode, settings.size);
  return replay(saved.state, [[Math.max(time, saved.state.time + 1), value]], math, type, settings.reversal)
    .items.filter((item) => item.id > saved.state.sequence).map((item) => ({ ...item, provisional: true }));
}

export function thresholds(state, reversal) {
  const { direction, level } = state;
  return direction ? [level + direction, level - direction * reversal] : [level + 1, level - 1];
}
