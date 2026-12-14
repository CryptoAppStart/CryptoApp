import assert from "node:assert/strict";
import test from "node:test";
import { mergeCandles, sourceResolution } from "../web/market-data.mjs";
import {
  aggregateTimeframe, closedInputs, grid, heikinAshi, olderGrid, provisionalGrid, thresholds, updateGrid,
} from "../web/chart-transforms.mjs";

const fixed = (reversal = 2) => ({ mode: "fixed", size: 10, reversal });
const pairs = (values) => values.map((value, index) => [(index + 1) * 60, value]);
const coords = (entries) => entries.map(({ from, to }) => [from, to]);

test("fixed Renko emits distinct bricks at exact boundaries and skips the overlap on reversal", () => {
  const { state } = updateGrid("renko", fixed(), null, pairs([100, 130, 111, 110, 70]));
  assert.deepEqual(coords(state.items), [[0, 1], [1, 2], [2, 3], [2, 1], [1, 0], [0, -1], [-1, -2], [-2, -3]]);
  assert.deepEqual(state.items.slice(0, 3).map(({ id, time }) => [id, time]), [[1, 120], [2, 120], [3, 120]]);
  assert.deepEqual(thresholds(state, 2), [-4, -1]);
});

test("one-brick reversal starts at the extreme for both directions", () => {
  const { state } = updateGrid("renko", fixed(1), null, pairs([100, 120, 110, 120]));
  assert.deepEqual(coords(state.items), [[0, 1], [1, 2], [2, 1], [1, 2]]);
});

test("percentage grids use geometric thresholds at low, high and exact near-threshold prices", () => {
  for (const anchor of [0.000001234, 1000000]) {
    const math = grid(anchor, "percent", 1);
    const config = { mode: "percent", size: 1, reversal: 2 };
    assert.equal(math.crossed(math.price(2), 1), 2);
    assert.equal(math.crossed(math.price(2) * (1 - 1e-10), 1), 1);
    assert.equal(math.crossed(math.price(-2) * (1 + 1e-10), -1), -1);
    const { state } = updateGrid("renko", config, null, pairs([anchor, math.price(2), math.price(0)]));
    assert.deepEqual(coords(state.items), [[0, 1], [1, 2], [1, 0]]);
  }
});

test("P&F extends X and O, uses three opposite boxes and retains the real source timestamps", () => {
  const { state } = updateGrid("pnf", fixed(3), null, pairs([100, 120, 130, 105, 100, 80, 110, 115, 150]));
  assert.deepEqual(coords(state.items), [[1, 3], [2, -2], [-1, 5]]);
  assert.deepEqual(state.items.map(({ direction }) => direction), [1, -1, 1]);
  assert.deepEqual(state.items.map(({ time, updated }) => [time, updated]), [[120, 180], [300, 360], [420, 540]]);
});

test("large moves retain the true Renko sequence and compact P&F ranges", () => {
  const input = pairs([1, 500001, 100]);
  const config = { mode: "fixed", size: 1, reversal: 3 };
  const { state } = updateGrid("pnf", config, null, input);
  assert.deepEqual(coords(state.items), [[1, 500000], [499999, 99]]);
  const renko = updateGrid("renko", { ...config, reversal: 2 }, null, input).state;
  assert.equal(renko.items.length, 1800);
  assert.equal(renko.items.at(-1).id, 999900);
});

test("reloading a saved grid preserves its active column and appends consistently after gaps", () => {
  const input = [[60, 100], [120, 130], [180, 100], [420, 80], [480, 110]];
  const old = updateGrid("pnf", fixed(3), null, input.slice(0, 3));
  const fromDisk = JSON.parse(JSON.stringify(old));
  const live = updateGrid("pnf", fixed(3), fromDisk, input.slice(2));
  assert.deepEqual(live, updateGrid("pnf", fixed(3), null, input));
  assert.deepEqual(updateGrid("pnf", fixed(3), live, input), live);
});

test("earlier pages are a separate seed and verified corrections are replayed", () => {
  const cached = updateGrid("renko", fixed(), null, [[180, 100], [240, 130], [300, 110]]);
  const previous = [[60, 80], [120, 120]];
  assert.deepEqual(updateGrid("renko", fixed(), cached, previous), cached);
  assert.ok(olderGrid("renko", fixed(), cached, previous).every((item) => item.id < 0 && item.time < cached.initial));
  const corrected = updateGrid("renko", fixed(), cached, [[300, 140]]);
  assert.deepEqual(coords(corrected.state.items), [[0, 1], [1, 2], [2, 3], [3, 4]]);
  const preview = provisionalGrid("renko", fixed(), corrected, 160, 315);
  assert.equal(preview.length, 2);
  assert.ok(preview.every((item) => item.provisional));
  assert.equal(corrected.state.sequence, 4);
});

const bar = (time, open, high, low, close, volume = 1) => ({ time, open, high, low, close, volume, version: 0 });

test("Heikin-Ashi initialization, recursion and current-candle re-evaluation", () => {
  const data = [bar(60, 10, 18, 8, 14), bar(120, 15, 19, 5, 9), bar(180, 20, 23, 16, 18)];
  const [first, second, third] = heikinAshi(data);
  assert.deepEqual([first.open, first.close, first.high, first.low], [12, 12.5, 18, 8]);
  assert.deepEqual([second.open, second.close, second.high, second.low], [12.25, 12, 19, 5]);
  assert.equal(third.low, 12.125);
  const revised = heikinAshi([data[0], data[1], { ...data[2], close: 22 }]);
  assert.deepEqual(revised.slice(0, 2), [first, second]);
  assert.equal(revised[2].close, 20.25);
});

test("10m and 75m aggregate aligned native 5m data, preserve gaps and seal only at the end", () => {
  assert.equal(sourceResolution("10m"), "5m");
  assert.equal(sourceResolution("75m"), "5m");
  assert.equal(sourceResolution("2h"), "2h");
  const rows = [bar(0, 21, 26, 20, 25, 2), bar(300, 25, 30, 19, 26, 3),
    bar(1200, 26, 28, 21, 24, null)];
  const result = aggregateTimeframe(rows, "10m");
  assert.deepEqual(result.map(({ time, close, volume }) => [time, close, volume]), [[0, 26, 5], [1200, 24, null]]);
  assert.deepEqual(closedInputs(rows, "10m", 599), []);
  assert.deepEqual(closedInputs(rows, "10m", 1800), [[600, 26]]);
  assert.deepEqual(closedInputs([bar(4200, 26, 28, 21, 24)], "75m", 4500), [[4500, 24]]);
});

test("live duplicate and out-of-order rows cannot interfere with confirmed REST replay", () => {
  const chart = new Map();
  const row = bar(60, 100, 120, 98, 110);
  mergeCandles(chart, [{ ...row, close: 120, version: 200 }]);
  mergeCandles(chart, [{ ...row, version: 199 }, { ...row, version: 200 }]);
  assert.equal(chart.get(60).close, 120);
  mergeCandles(chart, [row], 100);
  assert.equal(chart.get(60).close, 120);
  mergeCandles(chart, [row], 201);
  assert.deepEqual(closedInputs([...chart.values()], "1m", 120), [[120, 110]]);
});

test("rolling checkpoint keeps a long active column across compaction and reload", () => {
  const config = fixed(3);
  const inputs = pairs(Array.from({ length: 6005 }, (_, i) => 100 + i * 10));
  const stored = updateGrid("pnf", config, null, inputs);
  assert.equal(stored.inputs.length, 6000);
  assert.equal(stored.state.items.length, 1);
  const restored = updateGrid("pnf", config, JSON.parse(JSON.stringify(stored)), [[6006 * 60, 60150]]);
  assert.equal(restored.state.items.length, 1);
  assert.equal(restored.state.items[0].id, 1);
  assert.equal(restored.state.items[0].from, 1);
  assert.equal(restored.state.items[0].to, 6005);
});
