# Live Charts (web/)

The terminal uses one [TradingView Lightweight Charts](https://www.tradingview.com/lightweight-charts/) instance and public Delta Exchange India market data. It retains the exchange's last-trade price, per-contract OHLCV and volume in exchange units. Option prices are contract premiums.

- The selector follows every cursor in the live products catalogue and refreshes every five minutes while visible. Quotes refresh once a minute. Futures and options remain separate. Commodity groups use the exchange’s underlying asset name, symbol and tags because Delta does not expose a consistent commodity-class enum. Gold includes contracts on tokenized gold such as XAUT and PAXG when listed.
- Option filters use exchange metadata for underlying, UTC expiry, strike and type. Premium filters use the latest available last-traded premium. Contracts with unknown premiums stay visible when the premium range is unset.
- The 1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 1d and 1w charts use exchange bars. Local 10m and 75m buckets start at integer multiples of 600 and 4,500 seconds since the UTC epoch and aggregate native 5m candles. The 1mo chart groups daily bars into UTC calendar months. Timestamps are displayed in IST. Newly listed and illiquid contracts may have sparse bars. The terminal does not invent missing bars or volume.
- Load older candles by scrolling left or using the button below the chart. The chart keeps up to 6,000 source bars in memory for the selected instrument. It also reconciles recent candles through REST after reconnecting and every 30 seconds while visible. Each tab uses one socket with selected-contract subscriptions. The browser caches only active quotes and the selected history in memory. Persistent server storage and background services are independent of the chart.
- Search by contract symbol or underlying name. A supported `?symbol=…` link preselects that contract. The last selection and timeframe are stored locally.

## Chart types

Candlesticks, Line and Heikin-Ashi share the Lightweight Charts instance and one existing market-data connection. Line plots candle closes. Heikin-Ashi starts with the first source candle midpoint, uses up to 40 earlier candles as warm-up and labels the actual last traded price separately. Volume always comes from the actual candle series.

Renko and Point & Figure use a canvas with equal sequence spacing. They default to 1% and a 1m source. Percentage levels are `anchor × (1 + percentage/100)^n`; fixed levels are `anchor + n × size`. The initial confirmed close anchors each instrument, source timeframe and settings combination. Thresholds are compared at full precision with a floating-point boundary tolerance. Prices are formatted using the instrument's display precision. Renko reversals skip the overlapping interval for a two-brick reversal, while a P&F reversal starts one box from the previous extreme and includes all crossed boxes. Raw source candles remain authoritative.

Only REST-confirmed source closes feed the grid. An aggregated bucket must have its final native candle, so a missing final candle creates a gap in the inputs. Renko's optional provisional bricks use the forming close and never enter the checkpoint. Older pages before the saved anchor use a visually separated segment with the same price grid, so loading older data cannot rewrite the original path. Reconciled changes to stored confirmed closes can trigger a replay. Derived charts use no volume and have no effect on quotes or trade execution.

The browser keeps the last five grid configurations, up to 6,000 confirmed closes per configuration and a bounded render tail of 1,800 items. The active P&F column and a rolling calculation checkpoint are saved alongside the raw closes. Older corrections before a compacted checkpoint cannot be replayed from browser storage. No server-side historical data or collector configuration is changed. This Live Charts checkout has no existing indicator UI or TA-Lib integration.

Run chart data tests with `node --test tests/test_chart_transforms.mjs tests/test_live_market_data.mjs`.

Run it locally:

```powershell
python -m http.server 8060 --directory web
```

Then open http://127.0.0.1:8060.

Deploy it to the server (systemd `cryptoapp-chart`, served privately on the tailnet by `tailscale serve`). The server deploys **GitHub `main`** with a shallow, sparse git pull, so get your change onto `main` first:

```powershell
./deploy/deploy.ps1
```

The static deployment excludes [Long Only Algo Trading](../long_only/README.md). Its optional backend adds navigation only when separately enabled.
