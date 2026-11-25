// Live forming candle: streams Delta's public `candlestick_<res>` WebSocket channel and redraws
// the last candle of the Dash chart (#chart) on every update. When a new interval starts, it appends a
// new candle. The server's REST refresh (every --refresh seconds) still resyncs the full history.
// The chart's x values are naive IST strings "YYYY-MM-DD HH:MM:SS", set the same way in live_dash.py.
(function () {
  const UP = "#1baf7a", DN = "#e34948";
  const istKey = (us) => {
    const d = new Date(us / 1000 + 5.5 * 3600 * 1000); // shift to IST, then read the UTC fields
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}`;
  };

  function start(cfg) {
    const { symbol, ws: url, res } = cfg.dataset;
    let ws, retry = 1000, pending = null, raf = 0, lastMsgAt = 0;

    function apply(m) {
      const gd = document.querySelector("#chart .js-plotly-plot");
      if (!gd || !gd.data || !gd.data[0] || !window.Plotly) return;
      const c = gd.data[0], v = gd.data[1];
      const key = istKey(m.candle_start_time);
      const n = c.x.length, lastKey = n ? String(c.x[n - 1]).replace("T", " ").slice(0, 19) : "";
      const o = Number(m.open), h = Number(m.high), l = Number(m.low), cl = Number(m.close), vol = Number(m.volume || 0);
      const X = c.x.slice(), O = c.open.slice(), H = c.high.slice(), L = c.low.slice(), C = c.close.slice();
      const VY = v ? v.y.slice() : [], VC = v ? (Array.isArray(v.marker.color) ? v.marker.color.slice() : []) : [];
      if (key === lastKey) {
        const i = n - 1; O[i] = o; H[i] = h; L[i] = l; C[i] = cl; VY[i] = vol; VC[i] = cl >= o ? UP : DN;
      } else if (key > lastKey) {
        // New interval: append it, and drop the oldest candle so the window length stays the same.
        X.push(key); O.push(o); H.push(h); L.push(l); C.push(cl); VY.push(vol); VC.push(cl >= o ? UP : DN);
        if (X.length > 1) { [X, O, H, L, C, VY, VC].forEach((a) => a.shift()); }
      } else return; // a stale message for an older candle
      Plotly.restyle(gd, { x: [X], open: [O], high: [H], low: [L], close: [C] }, [0]);
      if (v) Plotly.restyle(gd, { x: [X], y: [VY], "marker.color": [VC] }, [1]);
      const col = cl >= o ? UP : DN, lay = {};
      if (gd.layout.shapes && gd.layout.shapes.length) Object.assign(lay, { "shapes[0].y0": cl, "shapes[0].y1": cl, "shapes[0].line.color": col });
      if (gd.layout.annotations && gd.layout.annotations.length)
        Object.assign(lay, { "annotations[0].y": cl, "annotations[0].text": cl.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) });
      if (Object.keys(lay).length) Plotly.relayout(gd, lay);
      const badge = document.querySelector("[data-f='candle']");
      if (badge) {
        const left = Math.max(0, Math.round((m.candle_start_time / 1000 + resSeconds(res) * 1000 - (Date.now() - skewMs)) / 1000));
        badge.textContent = `Forming ${res} candle · O ${o} H ${h} L ${l} C ${cl} · closes in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
        badge.style.color = col;
      }
    }

    // Use exchange time for the countdown, so a wrong PC clock doesn't skew it.
    let skewMs = 0;
    const resSeconds = (r) => ({ s: 1, m: 60, h: 3600, d: 86400, w: 604800 }[r.slice(-1)] * parseInt(r, 10));

    function connect() {
      ws = new WebSocket(url);
      ws.onopen = () => {
        retry = 1000;
        ws.send(JSON.stringify({ type: "enable_heartbeat" }));
        ws.send(JSON.stringify({ type: "subscribe", payload: { channels: [{ name: "candlestick_" + res, symbols: [symbol] }] } }));
      };
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data);
        if (m.type !== "candlestick_" + res || m.symbol !== symbol) return;
        if (m.timestamp) skewMs = Date.now() - m.timestamp / 1000;
        lastMsgAt = Date.now();
        pending = m; // coalesce bursts: draw at most ~8 times/s (a timer, unlike rAF, keeps running in background tabs)
        if (!raf) raf = setTimeout(() => { raf = 0; if (pending) { apply(pending); pending = null; } }, 120);
      };
      ws.onclose = () => { setTimeout(connect, retry); retry = Math.min(retry * 2, 30000); };
      ws.onerror = () => ws.close();
    }
    connect();
  }

  const wait = setInterval(() => {
    const cfg = document.getElementById("live-candle-cfg");
    if (cfg && !cfg.dataset.started) { cfg.dataset.started = "1"; clearInterval(wait); start(cfg); }
  }, 200);
})();
