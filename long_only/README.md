# Long Only Algo Trading

The optional Long Only backend implements an INR paper portfolio using public Delta
Exchange India futures data. The portfolio, market scanner and backtesting code are
preserved for independent review. No strategy or worker starts from the chart or
Market Data Engine packages.

## Disabled by default

The static dashboard uses port 8050. Its checkout excludes both `long_only/` and
`web/long-only/`. Only the optional Long Only HTTP handler adds the portfolio link
to the chart page. It loads the same chart assets and keeps their original feed.

The server entry point refuses startup before creating a database or threads unless
`CRYPTOAPP_LONG_ONLY_ENABLED` is explicitly set to `yes`. This switch is independent
of the collector permission flag. Starting the backend can resume a persisted session
and collect data even when no new position is opened. Keep it disabled for Phase 1.

The uninstalled `cryptoapp-long-only.service.example` documents the separate runtime
on loopback port 8051. No deployment script installs it. It requires its own environment,
virtual environment, state directory, authorized origin and operator allowlist.
Authenticated controls rely on a trusted Tailscale Serve proxy supplying identity headers.
This example does not configure that proxy.

## Offline regression tests

Use Python 3.9+ with SQLite JSON support and `long_only/requirements.txt`. Run
`python -m unittest discover -s tests -p 'test_long_only.py'` from the repository root.
These tests use fixtures, temporary databases and a loopback HTTP handler.

## Database and recovery

The example unit specifies `/var/lib/cryptoapp-long-only` with owner-only permissions. The example portfolio database path is `/var/lib/cryptoapp-long-only/portfolio.sqlite3` on the existing instance disk, outside the Git checkout. SQLite uses write-ahead logging and full synchronous commits. The additive version 1 schema creates isolated tables for settings, sessions, positions, trades, funding, funding adjustments, equity, markets, candles, scanner checkpoints, signals, commands and reports. Use an online SQLite backup or a coordinated disk backup to capture database contents consistently.

Pause and Stop prevent entries and preserve open-position stop monitoring. Restart invalidates pending signals, pauses entries, waits for valid executable quotes, then atomically closes positions, archives the session and opens a fresh running paper session. Funding events remain in their original trade and session. Archived P&L stays provisional while observations are missing. Delayed current-session funding recomputes the closed-trade ledger in its original deterministic order and affects future sizing. Open positions keep their original size and allocation.

The worker restores durable state, rebuilds missing 3-minute bars, checks available historical mark-price lows and fills any discovered stop at the next fresh executable quote. A detected gap in mark history for an open instrument blocks new entries while the worker retries and monitors live stops. A public candle cannot recover individual events within its partially observed boundary buckets.

## Execution and research assumptions

- The live trigger is Delta's mark price. Paper buys consume asks and paper sells consume bids. The worker uses fresh top-of-book levels and requests deeper public levels when needed. A missing or stale executable quote leaves the paper order waiting or the entry signal expiring.
- Eligible products are operational linear crypto futures with supported settlement, contract sizes and 20× leverage. Quantity rounds down to exchange lot size, so actual notional can fall below the INR margin times 20× target. Planned loss includes estimated fees, GST, stop slippage and funding. Actual simulated losses can exceed the plan during gaps, funding debits or thin liquidity.
- Verified exchange product fee fields take precedence unless an operator supplies an override. Paper market fills use the taker fee. Slippage is reported separately and reflected in the actual fill prices used for gross P&L.
- Funding uses exchange-published closed funding history and the mark at the due timestamp. The predicted stream supplies estimates. Unavailable observations remain pending. The history and journal show provisional status and the confirmed amount and source after reconciliation.
- Research uses a chronological portfolio simulation, next-open entries, gap-aware stop fills and prior-bar liquidity for spread and impact estimates. Historical candle lows proxy for live marks. Positions still open at the end are marked to market and shown separately.
- Historical studies use today's exchange product metadata and eligible universe. Delisted products, historical rule changes and unavailable candles can affect coverage. The dashboard reports missing bars and failed historical requests. Individual jobs are capped at 3.5 million requested instrument candles for the instance's memory and API quota.
- The historical candle table is independent of the original chart's rolling browser window. The worker keeps candle history, sessions, journals and funding on the Lightsail disk.

[Delta Exchange API](https://docs.delta.exchange/) · [Delta futures fees and GST](https://www.delta.exchange/support/solutions?articleId=80001177864) · [Delta India USD–INR conversion](https://guides.delta.exchange/delta-exchange-india-user-guide/account-setup/usd-inr-rate) · [Tailscale Serve identity headers](https://tailscale.com/docs/features/tailscale-serve#identity-headers)
