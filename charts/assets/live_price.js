// Live price panel: streams trades and ticker from Delta Exchange's public WebSocket (no login).
// Dash loads every file in charts/assets/ automatically. The panel reads its symbol from
// <div id="live-price" data-symbol="BTCUSD" data-ws="wss://...">.
(function () {
  const UP = "#1baf7a", DN = "#e34948", MUTED = "#898781";
  const fmt = (v, d = 1) => Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  const ist = (us) => new Date(us / 1000).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour12: false }) + " IST";

  function start(root) {
    const symbol = root.dataset.symbol || "BTCUSD";
    const url = root.dataset.ws || "wss://socket.india.delta.exchange";
    const $ = (id) => root.querySelector("[data-f='" + id + "']");
    let ws, last = null, retry = 1000, trades = 0, rateT0 = Date.now();

    const setStatus = (txt, ok) => { $("status").textContent = txt; $("dot").style.background = ok ? UP : DN; };

    function onTrade(t) {
      const p = Number(t.price);
      const el = $("price");
      el.textContent = fmt(p);
      if (last !== null && p !== last) {
        const c = p > last ? UP : DN;
        el.style.color = c;
        $("arrow").textContent = p > last ? "▲" : "▼";
        $("arrow").style.color = c;
      }
      last = p;
      const buy = t.buyer_role === "taker";
      $("trade").textContent = (buy ? "Buy " : "Sell ") + t.size + " @ " + fmt(p) + " · " + ist(t.timestamp);
      $("trade").style.color = buy ? UP : DN;
      trades++;
      const secs = (Date.now() - rateT0) / 1000;
      if (secs >= 10) { $("rate").textContent = (trades / secs).toFixed(1) + " trades/s"; trades = 0; rateT0 = Date.now(); }
    }

    function onTicker(m) {
      $("mark").textContent = fmt(m.mark_price, 2);
      if (m.quotes) { $("bid").textContent = fmt(m.quotes.best_bid); $("ask").textContent = fmt(m.quotes.best_ask); }
      if (m.open && m.close) {
        const ch = Number(m.close) - Number(m.open), pct = ch / Number(m.open) * 100;
        $("chg").textContent = (ch >= 0 ? "+" : "") + fmt(ch) + " (" + (ch >= 0 ? "+" : "") + pct.toFixed(2) + "%)";
        $("chg").style.color = ch >= 0 ? UP : DN;
      }
      if (m.funding_rate !== undefined) $("fr").textContent = Number(m.funding_rate).toFixed(4) + "%";
    }

    function connect() {
      setStatus("Connecting…", false);
      ws = new WebSocket(url);
      ws.onopen = () => {
        retry = 1000;
        ws.send(JSON.stringify({ type: "enable_heartbeat" }));
        ws.send(JSON.stringify({ type: "subscribe", payload: { channels: [
          { name: "all_trades", symbols: [symbol] },
          { name: "v2/ticker", symbols: [symbol] },
        ] } }));
        setStatus("Live · WebSocket", true);
      };
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data);
        if (m.type === "all_trades" && m.symbol === symbol) onTrade(m);
        else if (m.type === "all_trades_snapshot" && m.trades && m.trades.length && last === null) onTrade(m.trades[0]);
        else if (m.type === "v2/ticker" && m.symbol === symbol) onTicker(m);
      };
      ws.onclose = () => {
        setStatus("Disconnected; reconnecting in " + Math.round(retry / 1000) + "s", false);
        setTimeout(connect, retry);
        retry = Math.min(retry * 2, 30000);
      };
      ws.onerror = () => ws.close();
    }
    connect();
  }

  // The Dash layout renders after this script loads, so wait for the element to appear.
  const wait = setInterval(() => {
    const root = document.getElementById("live-price");
    if (root && !root.dataset.started) { root.dataset.started = "1"; clearInterval(wait); start(root); }
  }, 200);
})();
