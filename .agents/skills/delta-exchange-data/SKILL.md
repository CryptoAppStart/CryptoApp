---
name: delta-exchange-data
description: Pull crypto market data from Delta Exchange (India first, Global second) using only public, no-login, no-API-key endpoints. Use for anything involving Delta Exchange or crypto market data in this repo, such as OHLC candles/klines (including mark price, open interest, funding and index history), tickers, funding rates, order books, recent trades, product/contract lists, options chains and expiries, and live WebSocket streams (ticker, trades, l2 order book, mark price, candlesticks).
---

# Delta Exchange market data (public, no auth)

**Hard rule: never use API keys, login or signed requests.** Everything below is public. Endpoints that need auth
(`/v2/orders`, `/v2/positions`, `/v2/wallet/*`, `/v2/fills`, private WebSocket channels) return 401 and are out of scope for this repo.

Detailed references (all verified live on 2026-11-25): [references/rest.md](references/rest.md) and [references/websocket.md](references/websocket.md).

## Hosts

| | REST | WebSocket | Symbols |
|---|---|---|---|
| **India (default)** | `https://api.india.delta.exchange` | `wss://socket.india.delta.exchange` | perps `BTCUSD` `ETHUSD`; spot `BTC_INR`; options `C-BTC-61600-281126`; index `.DEXBTUSD` |
| Global | `https://api.delta.exchange` | `wss://socket.delta.exchange` | perps `BTCUSDT`; spot `BTC_USDT` (`BTCUSD` does not exist here) |

## REST quick reference (prefix `/v2`)

| Need | Call | Notes |
|---|---|---|
| Contract list | `/products?contract_types=perpetual_futures&states=live` | types: `perpetual_futures, spot, call_options, put_options, move_options, futures, ...`; cursor paging `after` |
| One contract | `/products/BTCUSD` | `contract_value` (0.001 BTC), `tick_size`, `spot_index.symbol` |
| Ticker(s) | `/tickers/BTCUSD` or `/tickers/BTCUSD,ETHUSD` | Unknown symbol gives `result:null`; `?symbols=` is ignored |
| All tickers | `/tickers?contract_types=perpetual_futures` | With no filter it returns all ~1.4k products (1.8 MB) |
| Options chain | `/tickers?contract_types=call_options,put_options&underlying_asset_symbols=BTC&expiry_date=28-11-2026` | Date **DD-MM-YYYY**; greeks and IV are in `greeks`, `quotes` |
| Order book | `/l2orderbook/BTCUSD?depth=20` | `buy[0]` = best bid; `depth` 1..1000; omit it for the full book |
| Recent trades | `/trades/BTCUSD` | Last 50 only; `result` is a flat array; no paging |
| Candles | `/history/candles?symbol=BTCUSD&resolution=5m&start=<s>&end=<s>` | **max 4000 rows**, newest first; see gotchas |
| Mark / OI / funding / index candles | symbol `MARK:BTCUSD`, `OI:BTCUSD`, `FUNDING:BTCUSD`, `.DEXBTUSD` | `volume` is null |
| Server time, maintenance | `/settings` | `server_time` µs, `under_maintenance`, `fiat_to_usd` |
| Rate-limit usage | `/rate_limits/quota` | Use `Invoke-RestMethod` (body arrives as bytes otherwise) |
| Also public | `/indices`, `/assets`, `/stats`, `/history/sparklines` | sparklines ignores `symbols` and returns every product |

Candle resolutions: `5s 1m 3m 5m 15m 30m 1h 2h 4h 6h 1d 1w` (anything else gives 400; the error message lists the allowed values).

## Gotchas
- **Time units**: candle `time`/`start`/`end` are **seconds**. Every other timestamp (tickers, trades, books, WebSocket, `server_time`) is **microseconds**.
  Ticker `time` (ISO) is stale, so use `timestamp`.
- **Candles**: newest first (so sort), and the current forming candle is included. `end` is inclusive. If a range holds more than 4000 candles you silently get only the
  newest 4000, so **page** with `scripts/` instead of making one big call.
- **FUNDING:** candles come back empty for short windows. Request ≥ 2 days and trim.
- **Mixed types**: many prices and sizes are strings (`mark_price`, book/trade `price`), while OHLC and ticker `close` are numbers. Cast everything.
  Derivative `size` is in contracts (× `contract_value` gives coins). Spot size is in coins.
- No `side` on trades: `buyer_role == "taker"` means an aggressive buy.
- Errors: `{"success":false,"error":...}`, where `error` is an object (`{"code":"bad_schema"|"invalid_contract",...}`) or a plain string. Always check `success`.
- Rate limit (documented): 20000 units per 5 min per IP. Candles, tickers, products and order book cost 3 units each. A 429 comes with `X-RATE-LIMIT-RESET` (ms). Keep a ~200 ms pause between pages.
- WebSocket: `mark_price` needs `MARK:`-prefixed symbols. A bad channel is reported **inside** the `subscriptions` ack, and a bad symbol fails silently.
  Prefer `l2_updates` (snapshot plus deltas with `sequence_no`) over `l2_orderbook` (a ~240 KB full book every 2-3 s). Send `{"type":"enable_heartbeat"}`.

## Copy-paste examples (PowerShell 7)

```powershell
$base = 'https://api.india.delta.exchange'
# Ticker: mark price, funding, OI, best bid/ask
$t = (Invoke-RestMethod "$base/v2/tickers/BTCUSD").result
"{0} mark={1} fr={2} oi={3} bid={4} ask={5} at {6}" -f $t.symbol, $t.mark_price, $t.funding_rate, $t.oi, $t.quotes.best_bid, $t.quotes.best_ask, [DateTimeOffset]::FromUnixTimeMilliseconds([long]($t.timestamp/1000)).UtcDateTime

# Last 24h of 5m candles (288 rows), sorted oldest first
$end = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); $start = $end - 86400
$c = (Invoke-RestMethod "$base/v2/history/candles?symbol=BTCUSD&resolution=5m&start=$start&end=$end").result | Sort-Object time
$c.Count; $c[-1]

# Top 5 levels of the order book
$ob = (Invoke-RestMethod "$base/v2/l2orderbook/BTCUSD?depth=5").result
$ob.buy | Select-Object price, size; $ob.sell | Select-Object price, size

# All live perps ranked by 24h USD turnover
(Invoke-RestMethod "$base/v2/tickers?contract_types=perpetual_futures").result | Sort-Object { [double]$_.turnover_usd } -Descending | Select-Object -First 5 symbol, close, turnover_usd
```

Helper scripts (run from the repo root; no credentials needed):

```powershell
# Any date range: pages automatically, writes CSV or JSON by extension
./.agents/skills/delta-exchange-data/scripts/Get-DeltaCandles.ps1 -Symbol BTCUSD -Resolution 1m -Days 7 -Out data/btc_1m.csv
./.agents/skills/delta-exchange-data/scripts/Get-DeltaCandles.ps1 -Symbol MARK:BTCUSD -Resolution 1h -Start 2026-11-01 -End 2026-11-20 -Out data/mark.json
# Live stream (JSON lines); channel spec is NAME or NAME:SYM1,SYM2
./.agents/skills/delta-exchange-data/scripts/Watch-DeltaWs.ps1 -Channel 'v2/ticker:BTCUSD','all_trades:BTCUSD' -Seconds 15
```

## Python (3.14 is installed; stdlib for REST, `websocket-client` for streaming)

```python
import json, time, urllib.request
BASE = "https://api.india.delta.exchange"
def get(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "cryptoapp-data/1.0"})
    d = json.load(urllib.request.urlopen(req, timeout=30))
    if not d.get("success"): raise RuntimeError(d)
    return d["result"]

end = int(time.time())
candles = sorted(get(f"/v2/history/candles?symbol=BTCUSD&resolution=1h&start={end-86400}&end={end}"), key=lambda c: c["time"])
print(len(candles), candles[-1])
print(get("/v2/tickers/BTCUSD")["mark_price"])
```

```powershell
python .agents/skills/delta-exchange-data/scripts/fetch_candles.py --symbol BTCUSD --resolution 5m --days 30 --out data/btc_5m.csv
python .agents/skills/delta-exchange-data/scripts/stream_ws.py --channel candlestick_1m:BTCUSD,ETHUSD --channel funding_rate:BTCUSD --seconds 60 --out data/live.jsonl
```

Minimal WebSocket client (Python):
```python
import json, websocket
ws = websocket.create_connection("wss://socket.india.delta.exchange")
ws.send(json.dumps({"type": "subscribe", "payload": {"channels": [{"name": "v2/ticker", "symbols": ["BTCUSD"]}, {"name": "all_trades", "symbols": ["BTCUSD"]}]}}))
for _ in range(10):
    print(json.loads(ws.recv())["type"])
ws.close()
```
