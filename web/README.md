# Live BTC chart (web/)

A static page built with [TradingView Lightweight Charts](https://www.tradingview.com/lightweight-charts/) (Apache-2.0; the TradingView attribution logo must stay visible). The browser pulls everything from Delta Exchange's public APIs, so there's no backend and no login:

- History comes from REST `/v2/history/candles`, resynced every 60 s and whenever the tab becomes visible again.
- The forming candle streams over WebSocket `candlestick_<res>`. When a new candle opens, the oldest drops off, so the window stays fixed.
- The last price and 24h change stream over WebSocket `all_trades` and `v2/ticker`.
- It's live 24/7 on the server, privately on the tailnet: https://cryptoapp.tailf6ef97.ts.net (Tailscale must be connected to the CryptoApp tailnet).
- Timeframes are 1m (2h window), 5m (6h), 15m (18h) and 1h (3d). Times are shown in IST. Add `?symbol=ETHUSD` to the URL for other symbols.
- The layout is responsive for phones, and can be added to a phone's home screen (it has a web manifest).

Run it locally:

```powershell
python -m http.server 8060 --directory web
```

Then open http://127.0.0.1:8060.

Deploy it to the server (systemd `cryptoapp-chart`, served privately on the tailnet by `tailscale serve`). The server deploys **GitHub `main`** with a shallow, sparse git pull, so get your change onto `main` first:

```powershell
./deploy/deploy.ps1
```

For the server-backed terminal section, see [Long Only Algo Trading](../long_only/README.md).
