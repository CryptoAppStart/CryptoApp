# Live Charts (web/)

The terminal uses one [TradingView Lightweight Charts](https://www.tradingview.com/lightweight-charts/) instance and public Delta Exchange India market data. It retains the exchange's last-trade price, per-contract OHLCV and volume in exchange units. Option prices are contract premiums.

- The selector follows every cursor in the live products catalogue and refreshes every five minutes while visible. Quotes refresh once a minute. Futures and options remain separate. Commodity groups use the exchange’s underlying asset name, symbol and tags because Delta does not expose a consistent commodity-class enum. Gold includes contracts on tokenized gold such as XAUT and PAXG when listed.
- Option filters use exchange metadata for underlying, UTC expiry, strike and type. Premium filters use the latest available last-traded premium. Contracts with unknown premiums stay visible when the premium range is unset.
- The 1m, 3m, 5m, 15m, 30m, 1h, 4h, 6h, 1d and 1w charts use exchange bars. The 1mo chart groups daily bars into UTC calendar months before displaying chart timestamps in IST. Newly listed and illiquid contracts may have sparse bars. The terminal does not invent missing bars or volume.
- Load older candles by scrolling left or using the button below the chart. The chart keeps up to 6,000 source bars in memory for the selected instrument. It also reconciles recent candles through REST after reconnecting and every 30 seconds while visible. Each tab uses one socket with selected-contract subscriptions. The browser caches only active quotes and the selected history in memory. Persistent server storage and background services are independent of the chart.
- Search by contract symbol or underlying name. A supported `?symbol=…` link preselects that contract. The last selection and timeframe are stored locally.

Run chart data tests with `node --test tests/test_live_market_data.mjs`.

Run it locally:

```powershell
python -m http.server 8060 --directory web
```

Then open http://127.0.0.1:8060.

Deploy it to the server (systemd `cryptoapp-chart`, served privately on the tailnet by `tailscale serve`). The server deploys **GitHub `main`** with a shallow, sparse git pull, so get your change onto `main` first:

```powershell
./deploy/deploy.ps1
```
