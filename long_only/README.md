# Long Only Algo Trading

Long Only Algo Trading runs one independent INR paper portfolio on the existing CryptoApp Lightsail instance. The server scans Delta Exchange India futures over public market-data APIs. The browser displays persisted state and sends authenticated control requests. The Live Chart remains on the existing terminal URL and uses its existing feed and timeframes.

## Run locally

Use Python 3.9 or newer with SQLite JSON functions. From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r long_only/requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m long_only.server --port 8050
```

Open `http://127.0.0.1:8050/long-only/` or select **Long Only Algo Trading** in the terminal navigation. The local database defaults to `data/long-only.sqlite3`. The page opens as a viewer unless the server receives a configured operator identity.

## Lightsail installation and health

The deployment uses the existing `cryptoapp-chart` systemd unit and Tailscale Serve listener on loopback port 8050. The same process serves the chart, the Long Only API and the background worker. The service starts at boot, restarts after a process failure and uses a watchdog tied to the committed worker heartbeat. A filesystem lock excludes a second worker on the same Lightsail database. The historical research thread uses an isolated simulation database.

Set the authorized Tailscale logins in the optional systemd environment file `/etc/cryptoapp-long-only.env` on Lightsail. Use the exact login shown in the Tailscale admin console.

```ini
CRYPTOAPP_LONG_ONLY_OPERATORS=operator@example.com,second-operator@example.com
```

Controls are disabled for viewers and for devices without a Tailscale user identity. The API accepts mutations over the configured same-origin Tailscale address, with an allowlisted `Tailscale-User-Login` added by Serve. Keep the port bound to loopback. The default origin is `https://cryptoapp.tailf6ef97.ts.net`. Set `CRYPTOAPP_LONG_ONLY_ORIGIN` only if the deployment uses a different origin.

The repository deployment uses `deploy/deploy.ps1` and `deploy/server-update.sh` to load GitHub `main`, install the pinned WebSocket client in the server virtual environment and restart the unit. The deployment uses the existing instance, tailnet route and instance disk. It can install the OS's Python packaging tools if needed. Under the repository's release workflow the main push and the deployment have separate approvals.

Verify on Lightsail with the existing `cryptoapp` SSH alias.

```sh
ssh cryptoapp 'systemctl is-enabled cryptoapp-chart && systemctl is-active cryptoapp-chart'
ssh cryptoapp 'curl -fsS http://127.0.0.1:8050/api/long-only/health'
ssh cryptoapp 'journalctl -u cryptoapp-chart -n 50 --no-pager'
```

Open the Long Only section from a Tailscale device and choose **Start Strategy**. The worker connects and warms market data before the first start. Record the current session ID, heartbeat and last processed candle. Close the browser and switch the test computer offline for at least two 3-minute intervals. From another tailnet device, or after reconnecting, verify the session ID is unchanged and the heartbeat and processed candle advanced. Compare the systemd journal or a new dashboard snapshot as needed. A host restart test should also confirm that the session ID and positions survive and that the WebSocket reconnects automatically. [Long Only Algo Trading](https://cryptoapp.tailf6ef97.ts.net/long-only/)

## Database and recovery

Systemd creates `/var/lib/cryptoapp-long-only` with owner-only permissions. The portfolio database lives at `/var/lib/cryptoapp-long-only/portfolio.sqlite3` on the existing instance disk, outside the Git checkout. SQLite uses write-ahead logging and full synchronous commits. The additive version 1 schema creates isolated tables for settings, sessions, positions, trades, funding, funding adjustments, equity, markets, candles, scanner checkpoints, signals, commands and reports. Use an online SQLite backup or a coordinated disk backup to capture database contents consistently.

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
