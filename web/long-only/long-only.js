(() => {
  "use strict";
  const api = "/api/long-only";
  const $ = (id) => document.getElementById(id);
  const cash = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
  const decimal = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 9 });
  const percent = new Intl.NumberFormat("en-IN", { style: "percent", maximumFractionDigits: 2 });
  const clock = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "medium",
  });
  const time = (value) => value ? clock.format(new Date(value * 1000)) + " IST" : "—";
  const inr = (value) => value == null ? "—" : cash.format(value);
  const num = (value) => value == null ? "—" : decimal.format(value);
  const pct = (value) => value == null ? "—" : percent.format(value);
  const reason = (value) => ({ atr_stop: "ATR stop", recovered_atr_stop: "Recovered ATR stop",
    restart: "Strategy restart", emergency: "Emergency close" })[value] || value;
  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const duration = (seconds) => seconds == null ? "—" :
    [Math.floor(seconds / 86400), Math.floor(seconds / 3600) % 24, Math.floor(seconds / 60) % 60]
      .map((n, i) => n ? n + ["d", "h", "m"][i] : "").filter(Boolean).join(" ") || "<1m";
  let state = null;
  let view = "paper";
  let busy = false;
  let lastDetail = 0;
  let noticeText = "";
  let selectedArchive = "";
  let selectedReport = "";
  let lastChartSymbol = "";
  let sessionAtRefresh = "";
  let journalQuery = "";
  let configLoaded = false;
  const controls = [...$("controls").querySelectorAll("button")];
  const dialog = $("confirmation");
  const restartCopy = [...$("confirm-copy").querySelectorAll("p")].map((p) => p.textContent);
  let dialogAction = "";

  async function fetchApi(path, options) {
    const result = await fetch(api + path, options);
    const data = await result.json();
    if (!result.ok) throw new Error(data.error || "Backend request failed");
    return data;
  }

  function post(path, body) {
    return fetchApi(path, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body) });
  }

  function metrics(target, rows) {
    target.replaceChildren(...rows.map(([label, value, sign]) => {
      const group = el("div");
      const result = el("dd", value ?? "—", sign > 0 ? "positive" : sign < 0 ? "negative" : "");
      group.append(el("dt", label), result);
      return group;
    }));
  }

  function table(target, headers, rows, empty) {
    if (!rows.length) {
      target.replaceChildren(el("p", empty, "muted"));
      return;
    }
    const tableNode = el("table");
    const head = tableNode.createTHead().insertRow();
    headers.forEach((value) => {
      const th = el("th", value);
      th.scope = "col";
      head.append(th);
    });
    const body = tableNode.createTBody();
    rows.forEach((row) => {
      const tr = body.insertRow();
      row.forEach((value) => {
        const td = tr.insertCell();
        if (value instanceof Node) td.append(value);
        else td.textContent = value ?? "—";
      });
    });
    target.replaceChildren(tableNode);
  }

  function updateNotice() {
    const text = noticeText || state?.command?.message ||
      (state?.command?.status === "processing" ? "Closing paper positions using fresh executable quotes…" : "") ||
      (state?.health?.incomplete?.length ? "Market recovery is incomplete for " + state.health.incomplete.join(", ") : "");
    $("notice").hidden = !text;
    $("notice").textContent = text;
  }

  function updateControls() {
    const status = state?.portfolio.status;
    const command = state?.command;
    const pending = command && ["processing", "pending"].includes(command.status);
    controls.forEach((button) => {
      const action = button.dataset.action;
      const relevant = { start: status === "stopped", stop: status !== "stopped",
        pause: status === "running", resume: status === "paused", restart: true,
        emergency: state?.portfolio.active > 0 };
      button.disabled = !state?.can_control || busy || pending || !relevant[action];
    });
    $("settings-form").querySelector("button").disabled = !state?.can_control || busy;
    $("research-form").querySelector("button").disabled = !state?.can_control || busy;
  }

  function reportError(error) {
    noticeText = error.message;
    updateNotice();
  }

  function updatePaper() {
    const p = state.portfolio;
    const h = state.health;
    metrics($("portfolio"), [
      ["Starting capital", inr(p.starting_capital)], ["Current equity", inr(p.equity)],
      ["Available capital", inr(p.available)], ["Used margin", inr(p.used)],
      ["Realized net P&L", inr(p.realized), p.realized], ["Unrealized P&L", inr(p.unrealized), p.unrealized],
      ["Unrealized net P&L", inr(p.unrealized_net), p.unrealized_net], ["Gross realized P&L", inr(p.gross), p.gross],
      ["Trading fees", inr(p.fees)], ["GST", inr(p.gst)], ["Confirmed funding", inr(p.confirmed_funding), p.confirmed_funding],
      ["Pending funding (estimated)", inr(p.pending_funding) + " · " + p.unresolved_funding + " events"],
      ["Margin per trade", inr(p.margin)], ["Escalation level", p.level], ["Consecutive losses", p.losses],
      ["Active positions", p.active + " / " + p.max_positions], ["Maximum drawdown", pct(p.max_drawdown)],
      ["Total trades", p.trades], ["Win rate", pct(p.win_rate)], ["Pending paper entries", (state.orders || []).length],
    ]);
    metrics($("worker"), [
      ["Strategy status", h.status], ["WebSocket", h.connected ? "Connected" : "Disconnected"],
      ["Last worker heartbeat", time(h.heartbeat)], ["Last market update", time(h.market_updated)],
      ["Last processed candle", time(h.last_candle ? h.last_candle + 180 : null)], ["Last database update", time(h.database_updated)],
      ["Worker uptime", duration(h.uptime)], ["Current session ID", p.id], ["Eligible instruments loaded", (h.scanned || 0) + " / " + (h.universe || 0)],
    ]);
    metrics($("capital"), [
      ["Allocated per trade", inr(p.margin)], ["Escalation cap", state.config.max_level],
      ["Losses toward doubling", p.losses + " / 2"], ["Drawdown limit", pct(state.config.drawdown_limit)],
    ]);
    table($("escalations"), ["Time", "Prior level", "New level"], p.escalation_history.slice().reverse()
      .map((entry) => [time(entry.time), entry.from, entry.to]), "No margin changes in this session.");
    const headers = ["Instrument", "Entry time", "Entry", "Current mark", "Margin", "Leverage", "Contracts",
      "Entry ATR", "Initial stop", "ATR trail", "Unrealized P&L", "Est. liquidation", "Entry level", "Planned loss"];
    table($("positions"), headers, state.positions.map((p) => [
      p.symbol, time(p.entered), num(p.entry_price), num(p.current_price) + (p.quote_stale ? " · stale" : ""),
      inr(p.margin), p.leverage + "×", num(p.quantity), num(p.entry_atr), num(p.initial_stop),
      num(p.stop) + (p.exit_trigger ? " · triggered" : ""), inr(p.unrealized), num(p.liquidation),
      p.entry_level, inr(p.planned_loss),
    ]), "No open paper positions.");
    scanner();
  }

  function scanner() {
    if (!state) return;
    const filter = $("scanner-search").value.toUpperCase().trim();
    const rows = state.scanner.filter((s) => s.symbol.includes(filter));
    table($("scanner"), ["Instrument", "Last close", "EMA 7", "EMA 12", "EMA 30", "ATR", "Last candle"],
      rows.map((s) => {
        const symbol = el("button", s.symbol);
        symbol.addEventListener("click", () => {
          $("instrument").value = s.symbol;
          drawCandles().catch(reportError);
        });
        return [symbol, num(s.close), num(s.fast), num(s.slow), num(s.trend), num(s.atr),
          s.count <= 120 ? "Warming up" : s.signal ? "Fresh crossover" : time(s.time + 180)];
      }), "Waiting for eligible markets or matching instruments.");
    const select = $("instrument");
    if (select.options.length !== state.scanner.length && state.scanner.length) {
      const prior = select.value;
      select.replaceChildren(...state.scanner.map((s) => el("option", s.symbol)));
      if (state.scanner.some((s) => s.symbol === prior)) select.value = prior;
    }
  }

  const charts = new Map();
  function series(target, kind) {
    if (!window.LightweightCharts || !target) return null;
    if (charts.has(target)) return charts.get(target);
    const chart = LightweightCharts.createChart(target, {
      autoSize: true, layout: { textColor: "#536178", attributionLogo: true },
      grid: { vertLines: { color: "#f0f2f6" }, horzLines: { color: "#f0f2f6" } },
      timeScale: { timeVisible: true, secondsVisible: false },
      localization: { timeFormatter: (seconds) => time(seconds - 19800) },
    });
    const item = kind === "candle" ? chart.addCandlestickSeries({ upColor: "#138365", downColor: "#b53f57",
      borderVisible: false, wickUpColor: "#138365", wickDownColor: "#b53f57",
      priceFormat: { type: "price", precision: 8, minMove: 1e-8 } }) : chart.addAreaSeries(
      kind === "drawdown" ? { lineColor: "#a12b49", topColor: "#fbe8ed", bottomColor: "#fff",
        priceFormat: { type: "custom", formatter: pct } } :
        { lineColor: "#28779d", topColor: "#dceef6", bottomColor: "#fff",
          priceFormat: { type: "custom", formatter: inr } });
    const result = { chart, item };
    charts.set(target, result);
    return result;
  }

  function drawCurve(target, data, kind) {
    const graph = series(target, kind);
    if (!graph) return;
    graph.item.setData([...new Map(data.map((point) => [
      Math.floor(point.time) + 19800, { time: Math.floor(point.time) + 19800,
        value: kind === "drawdown" ? point.drawdown : point.value },
    ])).values()]);
    graph.chart.timeScale().fitContent();
  }

  async function drawCandles() {
    const symbol = $("instrument").value;
    const rows = await fetchApi("/candles?symbol=" + encodeURIComponent(symbol));
    if (symbol !== $("instrument").value) return;
    const graph = series($("candle-chart"), "candle");
    if (!graph) return;
    graph.item.setData(rows.map((point) => ({ ...point, time: point.time + 19800 })));
    if (symbol !== lastChartSymbol) graph.chart.timeScale().fitContent();
    lastChartSymbol = symbol;
  }

  function tradeTable(target, trades) {
    table(target, ["Trade", "Instrument", "Entry", "Exit", "Margin", "Contracts", "Gross P&L", "Fees + GST",
      "Slippage", "Funding", "Net P&L", "Exit reason"], trades.slice().reverse().map((t) => {
      const details = el("details");
      details.append(el("summary", t.id.slice(0, 8)));
      const fields = [["Trade ID", t.id], ["Session", t.session], ["Leverage", t.leverage + "×"],
        ["Fixed ATR / distance", num(t.entry_atr) + " / " + num(t.distance)], ["Initial / final stop", num(t.initial_stop) + " / " + num(t.stop)],
        ["GST", inr(t.gst)], ["Pending funding", inr(t.pending_funding) + " · " + t.unresolved_funding + " events"],
        ["Entry escalation / consecutive losses after trade", t.entry_level + " / " + t.consecutive_losses],
        ["Cumulative net P&L", inr(t.cumulative_realized)]];
      fields.forEach(([label, value]) => details.append(el("div", label + " · " + value)));
      t.trailing.forEach((change) => details.append(el("div", time(change.time) + " · trail " + num(change.stop))));
      return [details, t.symbol, num(t.entry_price) + " · " + time(t.entered), num(t.exit_price) + " · " + time(t.exited),
        inr(t.margin), num(t.quantity), inr(t.gross), inr(t.fees + t.gst), inr(t.slippage), inr(t.confirmed_funding),
        inr(t.net), reason(t.reason)];
    }), "No closed trades match these filters.");
  }

  function fundingTable(target, funding) {
    table(target, ["Instrument", "Trade", "Due", "Status", "Estimated", "Confirmed amount", "Confirmed at", "Source"],
      funding.map((f) => [f.symbol, f.trade, time(f.due), f.confirmed ? "Confirmed" : "Pending", inr(f.estimate),
        inr(f.amount), time(f.confirmed), f.source]), "No funding events for this session.");
  }

  function options(select, rows, selected, none) {
    select.replaceChildren(...(rows.length ? rows.map(([id, label]) => {
      const node = el("option", label);
      node.value = id;
      return node;
    }) : [el("option", none)]));
    if (rows.some(([id]) => selected === id)) select.value = selected;
    return rows.length ? select.value : "";
  }

  function exports(base, includeFunding) {
    const wrap = el("div", null, "exports");
    const items = [["summary", "Summary CSV"], ["trades", "Trade CSV"], ["equity", "Equity and drawdown CSV"],
      ["coins", "Instrument CSV"], ["monthly", "Monthly CSV"]];
    if (includeFunding) items.push(["funding", "Funding CSV"]);
    items.forEach(([key, label]) => {
      const link = el("a", label, "button");
      link.href = api + base + "/" + key + ".csv";
      wrap.append(link);
    });
    return wrap;
  }

  function destroyCharts(target) {
    for (const [node, graph] of charts.entries()) {
      if (target.contains(node)) {
        graph.chart.remove();
        charts.delete(node);
      }
    }
  }

  function showReport(target, report, trades, base, session, funding) {
    destroyCharts(target);
    const data = el("dl", null, "metrics");
    const performance = [["Gross profit", inr(report.gross_profit)], ["Gross loss", inr(report.gross_loss)],
      ["Gross P&L", inr(report.gross_pnl)], ["Net P&L", inr(report.net_pnl), report.net_pnl],
      ["Final equity", inr(report.equity)], ["Return on capital", pct(report.return_on_capital)],
      ["Total trades", report.total_trades], ["Winners", report.winning_trades], ["Losers", report.losing_trades],
      ["Win rate", pct(report.win_rate)], ["Avg win", inr(report.average_win)], ["Avg loss", inr(report.average_loss)],
      ["Profit factor", num(report.profit_factor)], ["Expectancy", inr(report.expectancy)],
      ["Max drawdown", pct(report.max_drawdown)], ["Max losing streak", report.max_consecutive_losses],
      ["Highest escalation", report.highest_level], ["Fees", inr(report.fees)], ["GST", inr(report.gst)],
      ["Slippage", inr(report.slippage)], ["Confirmed funding", inr(report.funding)],
      ["Pending funding", inr(report.pending_funding) + " · " + report.unresolved_funding + " events"]];
    if (session) performance.unshift(["Started", time(session.started)], ["Ended", time(session.ended)],
      ["Starting capital", inr(session.starting_capital)]);
    metrics(data, performance);
    target.replaceChildren();
    if (report.unresolved_funding) target.append(el("p", "P&L is provisional while funding remains pending.", "notice"));
    target.append(data, exports(base, !!session));
    const curves = el("div", null, "columns");
    for (const [kind, label] of [["equity", "Equity curve"], ["drawdown", "Drawdown curve"]]) {
      const column = el("div");
      const canvas = el("div", null, "curve");
      column.append(el("h3", label), canvas);
      curves.append(column);
      drawCurve(canvas, report.equity_curve, kind);
    }
    target.append(curves);
    for (const [label, rows] of [["Instrument performance", report.coins], ["Monthly performance", report.monthly]]) {
      const wrap = el("div", null, "table-scroll");
      table(wrap, ["Group", "Trades", "Wins", "Net"], rows.map((r) => [r.group, r.trades, r.wins, inr(r.net)]), "No results.");
      target.append(el("h3", label), wrap);
    }
    if (session) {
      const escalation = el("div", null, "table-scroll");
      table(escalation, ["Time", "Prior level", "New level"], session.escalation_history
        .map((entry) => [time(entry.time), entry.from, entry.to]), "No escalation changes recorded.");
      target.append(el("h3", "Capital escalation history"), escalation);
    }
    if (report.coverage) {
      const missing = Object.entries(report.missing_bars);
      target.append(el("p", "Data coverage · " + Object.keys(report.coverage).length + " of " + missing.length +
        " instruments with candles · " + missing.reduce((sum, [, count]) => sum + count, 0) + " missing bars", "muted"));
      if (report.unavailable_requests.length) target.append(el("p", "Historical requests failed for " +
        report.unavailable_requests.join(", "), "notice"));
      const open = el("div", null, "table-scroll");
      table(open, ["Instrument", "Entry", "Last mark", "Contracts", "Stop"], report.open_positions.map(
        (p) => [p.symbol, num(p.entry_price), num(p.current_price), num(p.quantity), num(p.stop)]), "No open positions at the end.");
      target.append(el("h3", "Positions open at the end"), open);
    }
    const journal = el("div", null, "table-scroll");
    tradeTable(journal, trades);
    target.append(el("h3", "Complete trade history"), journal);
    if (funding) {
      const ledger = el("div", null, "table-scroll");
      fundingTable(ledger, funding);
      target.append(el("h3", "Funding ledger"), ledger);
    }
  }

  const day = (value) => Date.parse(value + "T00:00:00+05:30") / 1000;
  async function loadView(force = false) {
    if (!state) return;
    const intended = view;
    if (!force && Date.now() - lastDetail < 10000) return;
    lastDetail = Date.now();
    if (view === "paper") {
      const data = await fetchApi("/sessions/current/curves");
      if (view !== intended) return;
      drawCurve($("equity-chart"), data, "equity");
      drawCurve($("drawdown-chart"), data, "drawdown");
      await drawCandles();
    } else if (view === "performance") {
      const base = "/sessions/current";
      const data = await fetchApi(base);
      if (view === intended) showReport($("current-performance"), data.performance, data.trades, base, data.summary, data.funding);
    } else if (view === "journal") {
      const base = "/sessions/current";
      $("journal-export").href = api + base + "/trades.csv" + journalQuery;
      const data = await fetchApi(base + journalQuery);
      if (view !== intended) return;
      tradeTable($("journal-trades"), data.trades);
      fundingTable($("journal-funding"), data.funding);
    } else if (view === "history") {
      const sessions = (await fetchApi("/sessions")).filter((s) => s.ended);
      if (view !== intended) return;
      selectedArchive = options($("session-select"), sessions.map((s) => [
        s.id, time(s.started) + " · " + inr(s.realized) + (s.provisional ? " · provisional" : ""),
      ]), selectedArchive, "No archived sessions");
      if (!selectedArchive) {
        $("archive").replaceChildren(el("p", "Previous sessions appear here after a confirmed restart.", "muted"));
        return;
      }
      const id = selectedArchive;
      const base = "/sessions/" + id;
      const data = await fetchApi(base);
      if (view === intended && id === selectedArchive) showReport($("archive"), data.performance,
        data.trades, base, data.summary, data.funding);
    } else if (view === "research") {
      const jobs = await fetchApi("/reports");
      if (view !== intended) return;
      selectedReport = options($("report-select"), jobs.map((j) => [j.id, time(j.submitted) + " · " + j.status]),
        selectedReport, "No backtests");
      if (!selectedReport) return;
      const id = selectedReport;
      const base = "/reports/" + id;
      const data = await fetchApi(base);
      if (view !== intended || id !== selectedReport) return;
      if (data.result) showReport($("research-report"), data.result, data.result.trades, base);
      else $("research-report").replaceChildren(el("p", data.error || ("Backtest " + data.status +
        (data.progress ? " · " + data.progress.join(" / ") + " instruments" : "")), "muted"));
    } else if (view === "settings" && !configLoaded) {
      const percentFields = ["drawdown_limit", "maker_fee_override", "taker_fee_override", "gst",
        "funding_risk_rate", "backtest_participation"];
      for (const [key, value] of Object.entries(state.config)) {
        const input = $("settings-form").elements.namedItem(key);
        if (input) input.value = value == null ? "" : Number((value * (percentFields.includes(key) ? 100 : 1)).toFixed(8));
      }
      configLoaded = true;
    }
  }

  async function refresh() {
    try {
      state = await fetchApi("/state");
      const h = state.health;
      $("status").className = "status " + h.status;
      $("status").textContent = h.status.charAt(0).toUpperCase() + h.status.slice(1) +
        (state.can_control ? "" : " · Viewer");
      updateControls();
      if (view === "paper") updatePaper();
      const changed = state.portfolio.id !== sessionAtRefresh;
      sessionAtRefresh = state.portfolio.id;
      if (changed && !state.command) noticeText = "";
      updateNotice();
      await loadView(changed);
    } catch (error) {
      $("status").className = "status recovering";
      $("status").textContent = "Backend unavailable";
      state = null;
      updateControls();
      reportError(error);
    }
  }

  async function action(name) {
    if (busy || !state) return;
    busy = true;
    updateControls();
    noticeText = "";
    try {
      const result = await post("/control", { action: name, id: crypto.randomUUID(), session: state.portfolio.id });
      noticeText = result.status === "pending" || result.status === "processing" ?
        "Request accepted by the worker. The backend will continue processing." : "";
      await refresh();
      noticeText = "";
    } catch (error) {
      reportError(error);
    } finally {
      busy = false;
      updateControls();
      updateNotice();
    }
  }

  for (const button of controls) button.addEventListener("click", () => {
    const name = button.dataset.action;
    if (!["restart", "emergency"].includes(name)) {
      action(name);
      return;
    }
    dialogAction = name;
    const restart = name === "restart";
    $("confirm-title").textContent = restart ? "Restart Long Only Strategy?" : "Emergency close paper positions?";
    $("confirm-copy").replaceChildren(...(restart ? restartCopy : [
      "New entries will pause. Paper positions will close as executable bids become available.",
    ]).map((line) => el("p", line)));
    $("confirm-action").textContent = restart ? "Confirm Restart" : "Confirm Emergency Close";
    dialog.returnValue = "";
    dialog.showModal();
  });
  dialog.addEventListener("close", () => {
    if (dialog.returnValue === "confirmed") action(dialogAction);
  });
  $("views").addEventListener("click", (event) => {
    const next = event.target.dataset.view;
    if (!next) return;
    view = next;
    document.querySelectorAll(".view").forEach((panel) => { panel.hidden = panel.id !== view; });
    $("views").querySelectorAll("button").forEach((button) => {
      if (button.dataset.view === view) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    loadView(true).catch(reportError);
  });
  $("scanner-search").addEventListener("input", scanner);
  $("instrument").addEventListener("change", () => drawCandles().catch(reportError));
  $("session-select").addEventListener("change", (e) => {
    selectedArchive = e.target.value;
    loadView(true).catch(reportError);
  });
  $("report-select").addEventListener("change", (e) => {
    selectedReport = e.target.value;
    loadView(true).catch(reportError);
  });
  $("journal-filter").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const query = new URLSearchParams();
    for (const [key, value] of form) {
      if (value) query.set(key, key === "from" ? day(value) : key === "to" ? day(value) + 86400 : value.trim().toUpperCase());
    }
    for (const key of ["result", "reason"]) {
      if (query.has(key)) query.set(key, query.get(key).toLowerCase());
    }
    journalQuery = "?" + query;
    loadView(true).catch(reportError);
  });
  $("settings-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const percentages = ["drawdown_limit", "maker_fee_override", "taker_fee_override", "gst", "funding_risk_rate", "backtest_participation"];
    const config = {};
    for (const [key, value] of new FormData(event.target)) config[key] = value === "" ? null :
      Number(value) / (percentages.includes(key) ? 100 : 1);
    try {
      state.config = await post("/config", config);
      noticeText = "Strategy configuration saved.";
      updateNotice();
    } catch (error) {
      reportError(error);
    }
  });
  $("research-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const config = {};
    for (const key of ["max_level", "drawdown_limit"]) {
      if (form.get(key) !== "") config[key] = Number(form.get(key)) / (key === "drawdown_limit" ? 100 : 1);
    }
    const symbols = form.get("symbols").trim().toUpperCase().split(/[ ,]+/).filter(Boolean);
    const request = { start: day(form.get("from")), end: Math.min(day(form.get("to")) + 86400,
      Math.floor(Date.now() / 180000) * 180), capital: Number(form.get("capital")), config };
    // IST midnight is aligned to the exchange's 3-minute grid.
    if (symbols.length) request.symbols = symbols;
    try {
      selectedReport = (await post("/reports", request)).id;
      await loadView(true);
    } catch (error) {
      reportError(error);
    }
  });

  fetchApi("/research-limitations").then((items) => {
    $("limitations").replaceChildren(...items.map((item) => el("li", item)));
  }).catch(reportError);
  async function poll() {
    await refresh();
    setTimeout(poll, 5000);
  }
  poll();
})();
