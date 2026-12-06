import {
  WSS, DAY, SECONDS, MONTH, CATEGORIES, sourceResolution, request, discover,
  candle, aggregateMonths, mergeCandles, numeric, matches, monthStart,
} from "./market-data.mjs";

(() => {
  const IST = 5.5 * 3600;
  const PAGE_BARS = 300;
  const MAX_BARS = 6000;
  const $ = (id) => document.getElementById(id);
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const fmt = (v, d = 2) => v == null ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d });
  const saved = (key) => { try { return localStorage.getItem(key); } catch { return null; } };
  const save = (key, value) => { try { localStorage.setItem(key, value); } catch { /* storage unavailable */ } };
  const preferred = new URLSearchParams(location.search).get("symbol") || saved("chartSymbol");
  let res = saved("tf") || "5m";
  if (!Object.hasOwn(SECONDS, res) && res !== MONTH) res = "5m";
  let bars = [], vols = [], selected, current;
  let catalogue = [], quotes = new Map(), visibleCount = 40, catalogueError = "", quoteError = false;
  let ws, retry = 1000, retryTimer, lastFrame = 0, lastTrade = 0, lastCandle = 0, subscribed = [];
  // Chart setup
  const chart = LightweightCharts.createChart($("chart"), {
    autoSize: true,
    layout: { background: { type: "solid", color: "transparent" }, textColor: css("--muted"), fontFamily: "Inter, system-ui, sans-serif", fontSize: 11, attributionLogo: true },
    grid: { vertLines: { color: css("--grid") }, horzLines: { color: css("--grid") } },
    rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.24 } },
    timeScale: { borderVisible: false, timeVisible: true, secondsVisible: false, rightOffset: 4, barSpacing: 9 },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
    handleScroll: { vertTouchDrag: false },
  });
  const candles = chart.addCandlestickSeries({
    upColor: css("--up"), downColor: css("--dn"), borderVisible: false,
    wickUpColor: css("--up"), wickDownColor: css("--dn"),
    priceFormat: { type: "price", precision: 1, minMove: 0.5 },
  });
  const volume = chart.addHistogramSeries({ priceScaleId: "", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
  volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

  function applyTheme() {
    const up = css("--up"), dn = css("--dn");
    chart.applyOptions({ layout: { textColor: css("--muted") }, grid: { vertLines: { color: css("--grid") }, horzLines: { color: css("--grid") } } });
    candles.applyOptions({ upColor: up, downColor: dn, wickUpColor: up, wickDownColor: dn });
    volume.setData(vols.map(withVolColor));
  }
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", applyTheme);

  // Keep the candles filling the chart width. Lightweight Charts keeps bar spacing on resize, which would
  // leave empty space when the window grows, so refit on every size change until the user pans or zooms
  // themselves. A double-click (or a timeframe switch) returns to the auto-fit view.
  let userMoved = false;
  const fit = () => chart.timeScale().fitContent();
  ["wheel", "pointerdown", "touchstart"].forEach((ev) => $("chart").addEventListener(ev, () => { userMoved = true; }, { passive: true }));
  $("chart").addEventListener("dblclick", () => { userMoved = false; fit(); });
  new ResizeObserver(() => { if (!userMoved) requestAnimationFrame(fit); }).observe($("chart"));

  // Legend (crosshair)
  let hovering = false;
  function showLegend(b, v) {
    if (!b) {
      $("lgTime").textContent = "";
      for (const id of ["lgO", "lgH", "lgL", "lgC", "lgV"]) $(id).textContent = "—";
      return;
    }
    const up = b.close >= b.open, cls = up ? "up" : "dn";
    const d = new Date((b.time) * 1000);
    $("lgTime").textContent = d.toISOString().slice(5, 16).replace("T", " ").replace("-", "/");
    for (const [id, val] of [["lgO", b.open], ["lgH", b.high], ["lgL", b.low], ["lgC", b.close]]) { $(id).textContent = fmt(val); $(id).className = cls; }
    $("lgV").textContent = v?.value != null ? Intl.NumberFormat("en-US", { notation: "compact" }).format(v.value) : "—";
  }
  chart.subscribeCrosshairMove((p) => {
    const b = p.time && p.seriesData.get(candles);
    hovering = !!b;
    if (b) showLegend(b, vols.find((v) => v.time === p.time));
    else showLegend(bars[bars.length - 1], vols[vols.length - 1]);
  });


  const withVolColor = (v) => v.value == null ? { time: v.time } : ({
    time: v.time, value: v.value, color: css(v.up ? "--up" : "--dn") + "55",
  });

  function quote(row) {
    const price = numeric(row.close);
    const open = numeric(row.open);
    return {
      price, change: price != null && open > 0 ? (price - open) / open * 100 : null,
      time: numeric(row.timestamp) ?? 0, priceTime: numeric(row.timestamp) ?? 0,
    };
  }

  function showPrice() {
    const q = quotes.get(selected?.symbol);
    const digits = Math.min(12, Math.max(2, -Math.floor(Math.log10(selected?.tick || 0.01))));
    $("price").textContent = fmt(q?.price, digits);
    $("chgAbs").textContent = q?.change == null ? "—" : `${q.change >= 0 ? "+" : ""}${fmt(q.change)}%`;
    $("chg").className = `chg ${q?.change == null ? "" : q.change >= 0 ? "up" : "dn"}`;
  }

  function fillOptions(element, values, fallback, label = (value) => value) {
    const previous = element.value;
    element.replaceChildren(new Option(fallback, ""), ...values.map((value) => new Option(label(value), value)));
    if (values.includes(previous)) element.value = previous;
  }

  function renderCatalogue(reset = false) {
    if (reset) visibleCount = 40;
    const category = $("category").value;
    const pool = catalogue.filter((item) => item.category === category);
    const options = !["crypto", "commodity"].includes(category);
    $("optionFilters").hidden = !options;
    const unique = (items, field) => [...new Set(items.map((item) => item[field]).filter(Boolean))];
    if (options) {
      fillOptions($("underlying"), unique(pool, "underlying"), "All underlyings");
      const underlying = pool.filter((item) => !$("underlying").value || item.underlying === $("underlying").value);
      fillOptions($("expiry"), unique(underlying, "expiry").sort(), "All expiries");
      const expiry = underlying.filter((item) => !$("expiry").value || item.expiry === $("expiry").value);
      fillOptions($("strike"), unique(expiry, "strike").sort((a, b) => +a - +b), "All strikes");
      fillOptions($("side"), unique(underlying, "side").sort(), "All types");
    }
    const filters = options ? {
      underlying: $("underlying").value, expiry: $("expiry").value, strike: $("strike").value, side: $("side").value,
      min: numeric($("premiumMin").value), max: numeric($("premiumMax").value),
    } : { min: null, max: null };
    const results = pool.filter((item) => matches(item, $("instrumentSearch").value, filters, quotes.get(item.symbol)));
    const list = $("contracts");
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset.symbol : null;
    const scroll = reset ? 0 : list.scrollTop;
    list.replaceChildren(...results.slice(0, visibleCount).map((item) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.symbol = item.symbol;
      button.setAttribute("aria-pressed", String(selected?.symbol === item.symbol));
      const q = quotes.get(item.symbol);
      for (const value of [
        item.symbol,
        item.side ? `${item.side} · ${item.strike || "—"} · ${item.expiry || "—"}` : item.name,
        `${fmt(q?.price, 10)}${!item.side && q?.change != null ? ` · ${fmt(q.change)}%` : ""}`,
      ]) {
        const span = document.createElement("span");
        span.textContent = value;
        button.append(span);
      }
      return button;
    }));
    if (focused) [...list.children].find((el) => el.dataset.symbol === focused)?.focus({ preventScroll: true });
    list.scrollTop = scroll;
    $("moreContracts").hidden = results.length <= visibleCount;
    const summary = catalogue.length
      ? !pool.length ? "No active contracts in this category" : `${results.length} of ${pool.length} contracts`
      : "No catalogue loaded";
    $("catalogueStatus").textContent = [summary, catalogueError, quoteError ? "Quotes temporarily unavailable" : ""].filter(Boolean).join(" · ");
  }

  async function refreshCatalogue() {
    try {
      catalogue = await discover();
      catalogueError = "";
      const counts = new Map();
      for (const item of catalogue) counts.set(item.category, (counts.get(item.category) ?? 0) + 1);
      const category = $("category");
      const previous = category.value;
      category.replaceChildren(...CATEGORIES.map(([id, name]) => new Option(`${name} (${counts.get(id) ?? 0})`, id)));
      const active = catalogue.find((item) => item.symbol === selected?.symbol);
      const defaultInstrument = catalogue.find((item) => item.symbol === preferred) ??
        catalogue.find((item) => item.category === "crypto" && item.underlying === "BTC") ?? catalogue[0];
      category.value = previous || defaultInstrument?.category || "crypto";
      if (active) selected = active;
      else selectInstrument(defaultInstrument);
      const symbols = new Set(catalogue.map((item) => item.symbol));
      for (const symbol of quotes.keys()) if (!symbols.has(symbol)) quotes.delete(symbol);
    } catch {
      catalogueError = "Catalogue refresh failed. Retrying automatically.";
    }
    renderCatalogue();
  }

  async function refreshQuotes() {
    try {
      const data = await request("tickers", {});
      const bySymbol = new Map(data.result.map((row) => [row.symbol, row]));
      for (const { symbol } of catalogue) {
        const row = bySymbol.get(symbol);
        if (row) updateQuote(symbol, quote(row));
      }
      quoteError = false;
    } catch {
      quoteError = true;
    }
    showPrice();
    renderCatalogue();
  }

  function updateQuote(symbol, incoming) {
    const old = quotes.get(symbol);
    if (!old) quotes.set(symbol, incoming);
    else {
      if (incoming.time >= old.time) {
        old.change = incoming.change;
        old.time = incoming.time;
      }
      if (incoming.priceTime >= old.priceTime && incoming.price != null) {
        old.price = incoming.price;
        old.priceTime = incoming.priceTime;
      }
    }
  }

  function selectInstrument(item) {
    if (item?.symbol === selected?.symbol) return;
    selected = item;
    if (item) save("chartSymbol", item.symbol);
    $("symName").textContent = item ? `${item.name} · ${item.symbol}` : "Select an instrument";
    document.title = item ? `${item.symbol} · CryptoApp` : "Live Charts · CryptoApp";
    $("priceSource").textContent = item
      ? `${item.side ? "Option premium" : "Futures price"} · Last traded price · ${item.quote}` : "";
    if (item) {
      const tick = item.tick || 0.01;
      candles.applyOptions({ priceFormat: { type: "price", minMove: tick,
        precision: Math.min(12, Math.max(0, Math.ceil(-Math.log10(tick)) + (Number.isInteger(Math.log10(tick)) ? 0 : 1))) } });
    }
    showPrice();
    startChart();
  }

  $("category").addEventListener("change", () => {
    for (const id of ["instrumentSearch", "underlying", "expiry", "strike", "side", "premiumMin", "premiumMax"]) $(id).value = "";
    renderCatalogue(true);
  });
  for (const id of ["instrumentSearch", "premiumMin", "premiumMax"]) $(id).addEventListener("input", () => renderCatalogue(true));
  for (const id of ["underlying", "expiry", "strike", "side"]) $(id).addEventListener("change", () => renderCatalogue(true));
  $("moreContracts").addEventListener("click", () => { visibleCount += 40; renderCatalogue(); });
  $("contracts").addEventListener("click", (event) => {
    const symbol = event.target.closest("button")?.dataset.symbol;
    if (symbol) {
      selectInstrument(catalogue.find((item) => item.symbol === symbol));
      renderCatalogue();
    }
  });

  function markTf() {
    for (const button of $("tf").querySelectorAll("button")) {
      const active = button.dataset.res === res;
      button.classList.toggle("on", active);
      button.setAttribute("aria-pressed", String(active));
    }
  }

  function startChart() {
    current?.abort.abort();
    if (current?.frame) cancelAnimationFrame(current.frame);
    lastTrade = lastCandle = 0;
    userMoved = false;
    hovering = false;
    bars = [];
    vols = [];
    candles.setData([]);
    volume.setData([]);
    showLegend();
    current = selected && {
      symbol: selected.symbol, started: Date.now(), res, source: sourceResolution(res), abort: new AbortController(),
      rows: new Map(), oldest: null, newest: null, loading: false, exhausted: false, frame: 0, redraw: false,
    };
    $("foot").textContent = current ? "Loading candles…" : "";
    $("older").disabled = true;
    updateSubscription();
    if (current) void history(current, "initial");
  }

  function renderChart(state, preserve = false) {
    const ordered = [...state.rows.values()].sort((a, b) => a.time - b.time);
    const rows = state.res === MONTH ? aggregateMonths(ordered) : ordered;
    const previousFirst = bars[0]?.time;
    const range = preserve && userMoved ? chart.timeScale().getVisibleLogicalRange() : null;
    const nextBars = rows.map(({ time, open, high, low, close }) => ({ time: time + IST, open, high, low, close }));
    const nextVolumes = rows.map(({ time, volume, open, close }) => ({ time: time + IST, value: volume, up: close >= open }));
    const last = nextBars.at(-1);
    if (!preserve && last && bars.length && nextBars.length <= bars.length + 1 &&
        nextBars[0].time === previousFirst && last.time >= bars.at(-1).time) {
      candles.update(last);
      volume.update(withVolColor(nextVolumes.at(-1)));
    } else {
      candles.setData(nextBars);
      volume.setData(nextVolumes.map(withVolColor));
    }
    bars = nextBars;
    vols = nextVolumes;
    if (range) {
      const shift = bars.findIndex((bar) => bar.time === previousFirst);
      if (shift >= 0) chart.timeScale().setVisibleLogicalRange({ from: range.from + shift, to: range.to + shift });
    } else if (!userMoved && preserve) fit();
    if (!hovering) showLegend(bars.at(-1), vols.at(-1));
  }

  function historyStatus(state) {
    const count = bars.length;
    const label = state.res === MONTH ? "monthly candles from Delta daily data" : `${state.res} candles`;
    $("foot").textContent = count
      ? `${count} ${label} · IST${count < 2 ? " · Limited trade history" : ""}${state.exhausted ? " · Earliest available history reached" : ""}`
      : "No trade candles in this range. Try an older range or a different timeframe.";
  }

  async function history(state, mode) {
    if (!state || state !== current || state.loading || (mode === "older" && state.exhausted)) return;
    state.loading = true;
    $("older").disabled = true;
    const step = SECONDS[state.source];
    const now = Math.floor(Date.now() / 1000);
    let end = mode === "older" ? state.oldest - 1 : now;
    let start = end - step * PAGE_BARS;
    if (state.res === MONTH) {
      const date = new Date(start * 1000);
      start = Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), 1) / 1000;
    }
    if (mode === "recover" && state.newest) {
      start = Math.max(state.newest - step, now - MAX_BARS * step);
      if (state.res === MONTH) start = monthStart(start);
    }
    const launch = catalogue.find((item) => item.symbol === state.symbol)?.launch;
    const earliest = launch ? Math.max(0, Math.floor(launch - step)) : 0;
    start = Math.max(start, earliest);
    const requestStarted = Date.now() * 1000;
    try {
      // Recover forward in bounded pages so a disconnect can span more than one exchange response.
      for (let cursor = start; cursor <= end;) {
        const pageEnd = Math.min(end, cursor + 999 * step);
        const data = await request("history/candles", { symbol: state.symbol,
          resolution: state.source, start: cursor, end: pageEnd }, state.abort.signal);
        if (state !== current) return;
        mergeCandles(state.rows, data.result.map((row) => candle(row)).filter(Boolean), requestStarted);
        cursor = pageEnd + 1;
      }
      if (state !== current) return;
      state.oldest = Math.min(state.oldest ?? start, start);
      state.newest = Math.max(state.newest ?? 0, ...state.rows.keys());
      if (state.rows.size > MAX_BARS) {
        const timestamps = [...state.rows.keys()].sort((a, b) => a - b);
        for (const time of timestamps.slice(0, -MAX_BARS)) state.rows.delete(time);
        state.memoryLimit = true;
      }
      if (start <= earliest) state.exhausted = true;
      renderChart(state, true);
      historyStatus(state);
      if (state.memoryLimit) $("foot").textContent += " · Session history limit reached";
    } catch {
      if (state === current) $("foot").textContent = "Candle history unavailable. Retrying automatically.";
    } finally {
      state.loading = false;
      if (state === current) $("older").disabled = state.oldest === null || state.exhausted || !!state.memoryLimit;
    }
  }

  $("older").addEventListener("click", () => void history(current, "older"));
  chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
    if (range && userMoved && range.from < 8 && !$("older").disabled) void history(current, "older");
  });
  $("tf").addEventListener("click", (event) => {
    const next = event.target.closest("button")?.dataset.res;
    if (next && next !== res) {
      res = next;
      save("tf", res);
      markTf();
      startChart();
    }
  });

  function connection(text, live = false) {
    $("connText").textContent = text;
    $("dot").classList.toggle("live", live);
  }

  function updateSubscription() {
    if (ws?.readyState !== WebSocket.OPEN) return;
    const next = current ? ["all_trades", "v2/ticker", `candlestick_${current.source}`].map((name) => ({
      name, symbols: [current.symbol],
    })) : [];
    const has = (list, candidate) => list.some((item) => item.name === candidate.name && item.symbols[0] === candidate.symbols[0]);
    for (const [type, channels] of [
      ["unsubscribe", subscribed.filter((item) => !has(next, item))],
      ["subscribe", next.filter((item) => !has(subscribed, item))],
    ]) {
      if (channels.length) ws.send(JSON.stringify({ type, payload: { channels } }));
    }
    subscribed = next;
    connection(next.length ? "Waiting for market data…" : "Connected");
  }

  function connect() {
    connection("Connecting…");
    const socket = ws = new WebSocket(WSS);
    lastFrame = Date.now();
    socket.onopen = () => {
      subscribed = [];
      lastTrade = lastCandle = 0;
      socket.send(JSON.stringify({ type: "enable_heartbeat" }));
      updateSubscription();
      if (current) void history(current, "recover");
    };
    socket.onmessage = ({ data }) => {
      lastFrame = Date.now();
      retry = 1000;
      let message;
      try { message = JSON.parse(data); } catch { return; }
      const state = current;
      if (!state || message.symbol !== state.symbol) return;
      if (message.type === `candlestick_${state.source}`) {
        const row = candle(message, true);
        if (!row || row.time < Math.max(state.newest - 2 * SECONDS[state.source], 0)) return;
        const previous = state.rows.get(row.time);
        mergeCandles(state.rows, [row]);
        if (state.rows.get(row.time) === previous) return;
        state.redraw ||= state.newest != null && row.time < state.newest;
        state.newest = Math.max(state.newest ?? 0, row.time);
        if (row.version > (Date.now() - 90000) * 1000) lastCandle = Date.now();
        if (state.rows.size > MAX_BARS) {
          state.rows.delete(Math.min(...state.rows.keys()));
          state.memoryLimit = true;
          $("older").disabled = true;
        }
        if (!state.frame) state.frame = requestAnimationFrame(() => {
          state.frame = 0;
          if (state !== current) return;
          renderChart(state, state.redraw);
          state.redraw = false;
          if (state.oldest !== null) historyStatus(state);
        });
      } else if (message.type === "v2/ticker") {
        updateQuote(state.symbol, quote(message));
        showPrice();
      } else if (message.type === "all_trades") {
        const price = numeric(message.price);
        const time = numeric(message.timestamp);
        if (price != null && time != null) {
          updateQuote(state.symbol, { price, priceTime: time, time: -1 });
          showPrice();
          if (time > (Date.now() - 90000) * 1000) lastTrade = Date.now();
        }
      }
      marketStatus();
    };
    socket.onerror = () => socket.close();
    socket.onclose = () => {
      connection("Reconnecting…");
      clearTimeout(retryTimer);
      retryTimer = setTimeout(connect, retry);
      retry = Math.min(retry * 2, 30000);
    };
  }

  markTf();
  void refreshCatalogue().then(refreshQuotes);
  connect();
  setInterval(() => { if (!document.hidden) void refreshCatalogue().then(refreshQuotes); }, 5 * 60 * 1000);
  setInterval(() => { if (!document.hidden) void refreshQuotes(); }, 60000);
  setInterval(() => { if (!document.hidden && current) void history(current, "recover"); }, 30000);
  function marketStatus() {
    if (!current || ws?.readyState !== WebSocket.OPEN) return;
    const now = Date.now();
    if (now - lastCandle < 90000) connection("Live", true);
    else if (now - lastTrade < 90000) connection("Live trades · candles via REST", true);
    else if (now - Math.max(lastTrade, lastCandle, current.started ?? 0) >= 90000) {
      connection("Stale · no recent trades or candle updates");
    }
  }
  setInterval(() => {
    if (ws && [WebSocket.CONNECTING, WebSocket.OPEN].includes(ws.readyState) && Date.now() - lastFrame > 45000) ws.close();
    else marketStatus();
  }, 10000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      void refreshCatalogue().then(refreshQuotes);
      if (current) void history(current, "recover");
    }
  });
})();
