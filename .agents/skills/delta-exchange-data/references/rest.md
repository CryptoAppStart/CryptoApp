# Delta Exchange public REST API: detailed reference

Everything here was **verified live without any API key on 2026-11-25** unless a line is marked
**[documented, not verified]**. Official docs: https://docs.delta.exchange (single page, India-focused).

| Host | Base URL | Symbol style |
|---|---|---|
| India (primary) | `https://api.india.delta.exchange` | `BTCUSD`, `ETHUSD` perps (USD-settled); spot `BTC_INR`; options `C-BTC-61600-281126` |
| Global | `https://api.delta.exchange` | `BTCUSDT` perps; spot `BTC_USDT`; `BTCUSD` does **not** exist on Global |
| India testnet [documented, not verified] | `https://cdn-ind.testnet.deltaex.org` | |

All paths are prefixed with `/v2`. Responses look like `{"success": true, "result": ..., "meta": {...}}`.

## Conventions and units

- **Timestamps**: `timestamp`, `last_updated_at`, `server_time` and all WebSocket times are **microseconds** since the epoch.
  Candle `time` and the candle `start`/`end` query params are **seconds**. Ticker `time` is an ISO string that was observed to be about a day
  stale, so use `timestamp` instead.
- **Numbers**: mixed. In tickers, `close/open/high/low/volume/turnover*` are JSON numbers, while `mark_price`, `spot_price`, `oi*`, `funding_rate`,
  `quotes.*` and `greeks.*` are **strings**. Order-book and trade `price` are strings. Derivatives `size` is an integer **contract count**, while spot `size` is
  a string in base-asset units. Candle OHLC values are numbers. Always cast explicitly.
- **Contracts**: `contract_value` in the product gives the size of one contract (BTCUSD India: 0.001 BTC). The ticker's `size` and `oi_contracts` are in contracts,
  and `oi` and `volume` are in coins (`oi_value_symbol`).
- **Option symbols**: `C|P-<UNDERLYING>-<STRIKE>-<DDMMYY>` (e.g. `P-BTC-57600-281126`). MOVE options look like `MV-BTC-58400-261126`.
- India perps include tokenised stocks and ETFs (`AAPLBUSD`, `NVDAXUSD`, `SPYBUSD`, ...) as well as crypto (`BTCUSD`, `1000PEPEUSD`, ...).
- A `User-Agent` header is wise. The docs mention a CDN block (`{"error":"Forbidden","message":"Request blocked by CDN"}`) for requests without one, but plain
  curl, Python urllib and PowerShell defaults all worked in testing.

## Endpoints

### GET /v2/products
List contracts. Params:
- `contract_types`: comma-separated. Allowed values (taken from the server's validation error): `futures, perpetual_futures, call_options, put_options,
  interest_rate_swaps, move_options, spreads, turbo_call_options, turbo_put_options, spot, options_combos, tracker, binary_call_options, binary_put_options`.
- `states`: `live | expired | upcoming` (comma-separated).
- `page_size`: observed default `meta.limit` = **3000** (the docs say 100). Paging uses the `after`/`before` cursors from `meta`: pass `after=<meta.after>`, URL-encoded.
  Verified that page 1 and page 2 do not overlap.
- `meta`: `{after, before, limit, total_count}`.

Observed counts (live): India has 262 perps, 4 spot (`BTC_INR ETH_INR SOL_INR XRP_INR`), about 1163 call+put options and 4 move options, with **0 dated futures**.
Global has 6 perps (`BTCUSDT ETHUSDT SOLUSDT XRPUSDT DOGEUSDT PAXGUSDT`), 6 spot (`BTC_USDT ... USDC_USDT`), binary options and options.
`states=expired` caps `total_count` at 10000.

Key fields: `id, symbol, description, contract_type, state, trading_status, notional_type (vanilla|inverse), contract_value, contract_unit_currency,
tick_size (string), launch_time (ISO), settlement_time, strike_price, initial_margin, maintenance_margin, default_leverage, maker_commission_rate,
taker_commission_rate, funding_method, annualized_funding, position_size_limit, price_band, underlying_asset{symbol,id,...}, quoting_asset,
settling_asset, spot_index{symbol (.DEXBTUSD), ...}, product_specs, is_quanto`. The full list is about 1.4k products and 2 MB, so filter.

### GET /v2/products/{symbol}
Returns one product. The numeric id also works (`/v2/products/27`). An unknown symbol gives **HTTP 400** `{"error":{"code":"invalid_contract"},"success":false}`.

### GET /v2/tickers
- With no params it returns **all** products (about 1433 on India, 1.8 MB).
- `contract_types=perpetual_futures` (or `spot`, `call_options,put_options`, ...).
- `underlying_asset_symbols=BTC` (e.g. with options).
- `expiry_date=DD-MM-YYYY`. Any other format gives HTTP 400 `{"error":"Invalid date format. Expected format: DD-MM-YYYY","success":false}`.
- `symbols=` is **ignored** (it returns everything). Use the path form below for specific symbols.
- **Options chain**: `/v2/tickers?contract_types=call_options,put_options&underlying_asset_symbols=BTC&expiry_date=28-11-2026`
  returned 44 strikes. Expiries can be listed by parsing `symbol.split('-')[3]` from the tickers or products response.

### GET /v2/tickers/{symbol}
Pass a single symbol to get an object, or **comma-separated symbols** (`/v2/tickers/BTCUSD,ETHUSD`) to get an array. An unknown symbol gives HTTP 200 with
`result: null`, so check for null.
Fields: `symbol, product_id, contract_type, timestamp (µs), close, open, high, low (24h, numbers), mark_price, spot_price, mark_basis, funding_rate
(string, per 8h interval; e.g. "0.0073", which appears to be a **percent**, i.e. 0.0073%; the unit is [not verified]), oi, oi_contracts, oi_value, oi_value_usd, oi_change_usd_6h, volume, size, turnover, turnover_usd,
ltp_change_24h, mark_change_24h, mark_high_24h, mark_low_24h, price_band{lower_limit,upper_limit}, quotes{best_bid,best_ask,bid_size,ask_size,bid_iv,
ask_iv,mark_iv,impact_mid_price}, greeks{delta,gamma,theta,vega,rho,spot} (options; null for perps), mark_vol, strike_price, tick_size, contract_value,
underlying_asset_symbol, tags, description`.
Note: on Global spot (`BTC_USDT`) `close` was empty and `mark_price` was a placeholder ("48000"), so use `spot_price`.

### GET /v2/l2orderbook/{symbol}?depth=N
`result: {symbol, last_updated_at (µs), buy:[{price (string), size (int contracts or string spot), depth (string cumulative)}], sell:[...]}`.
With no `depth` you get the full book (about 2000 levels a side for BTCUSD). `depth=1..1000` was verified to return exactly N levels. `buy[0]` is the best bid
and `sell[0]` is the best ask. Works for spot (`BTC_INR`) and on Global. An unknown symbol gives 400 `invalid_contract`.

### GET /v2/trades/{symbol}
`result` is a **flat array** (the docs show `result.trades`, which is wrong) of the **last 50 trades**, newest first:
`{symbol, price (string), size, timestamp (µs, truncated to whole seconds), buyer_role, seller_role}` (maker|taker). There is no `side` field:
aggressor = `buyer_role == "taker"` means a buy. `limit` is ignored. There is no history paging. For more, stream `all_trades` over WebSocket.

### GET /v2/history/candles
Required params: `symbol`, `resolution`, `start`, `end` (**unix seconds**). Microsecond `start`/`end` gives HTTP 400.
- `resolution` allowed values (per the server): **`5s, 1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 1d, 1w`** (all verified). `12h`, `2w`, `7d`, `1M` give 400 bad_schema.
  The WebSocket also has `candlestick_12h`.
- **At most 4000 candles per response** (the docs say 2000; 4000 observed). If the range holds more, the **newest 4000 up to `end`** come back, so you must page.
  To page: walk forward in windows of `4000 * resolution_seconds`, de-duplicate on `time` (`end` is inclusive) and sort. See `scripts/fetch_candles.py`.
- Rows `{time (s, candle open), open, high, low, close, volume}` come **newest first**. The current (still forming) candle is included.
  `volume` is in contracts for derivatives and in base coin for spot. It is `null` for MARK/OI/FUNDING/index series.
- Missing params give 400 with `schema_errors` (`start is required`). An unknown symbol gives 200 with `[]`.
- History: BTCUSD India 1d goes back to 2023-12-29. 1m data was available at least 800 days back, and 5s at least 3 days back.
- **Symbol prefixes** (India; Global works the same with USDT symbols):
  | symbol | result |
  |---|---|
  | `MARK:BTCUSD` | mark-price OHLC ✅ (also works for options: `MARK:C-BTC-61600-281126`) |
  | `OI:BTCUSD` | open interest OHLC in coins ✅ |
  | `FUNDING:BTCUSD` | funding rate OHLC ✅ (quirk below) |
  | `.DEXBTUSD` (index symbol from `product.spot_index.symbol`) | index/spot price OHLC ✅ |
  | `INDEX:...`, `SPOT:...`, `MARK:BTC_INR` | empty `[]` ❌ |
- **FUNDING quirk**: short windows (≤4h) return `[]`, and a 12h window returned only the last 5 hours. Ask for at least 2 days and trim locally.
  The values are on the same scale as the ticker `funding_rate`.
- Spot candles work on India (`BTC_INR`). Global `BTC_USDT` 1h was empty because it is illiquid, while 1d returned rows.

### GET /v2/history/sparklines
**Ignores `symbols`** and returns about 1433 keys (every product, 290 KB) of `[[unix_s, last_price], ...]` (hourly, about 24 points). `MARK:` keys are not
honoured. Only useful for bulk 24h mini-charts.

### GET /v2/indices
India has 518 indices and Global has 20. Fields: `id, symbol (.DEXBTUSD), index_type (spot_pair|fixed_interest_rate|floating_interest_rate), tick_size,
price_method (ltp...), constituent_exchanges[{name,weight}], underlying_asset_id, quoting_asset_id, description, is_composite`.

### GET /v2/assets
India has 297 assets and Global has 171: `id, symbol, name, precision, deposit_status, withdrawal_status, networks, ...`.

### GET /v2/stats
`{futures:{last_24h_volume,last_7_days_volume}, options:{...}, last_7_days_volume, total_volume}` (USD notional, numbers). The documented field
names (`last_30_days_volume`) differ from what came back.

### GET /v2/settings
Public exchange config: `server_time (µs)`, `fiat_to_usd {asset_to_fiat_value: 85}` (India INR per USD conversion used by the UI), `under_maintenance ("false")`,
`maintenance_mode`, `maintenance_start_time`, `app_status ("live")`, `allowed_margin_modes`, `enabled_wallets`, and more. Useful as a clock and health check.

### GET /v2/rate_limits/quota
`{"current_quota": 282, "remaining_time_in_milliseconds": 17510}`. It works without auth (per IP). `current_quota` **grew** as I made requests, so it looks like
units *used* in the current window and not units remaining. Note: `Invoke-WebRequest` returns this body as bytes, so use `Invoke-RestMethod`.

### Needs auth (gives 401 `{"error":"unauthorized","success":false}`)
`/v2/fills`, `/v2/orders*`, `/v2/positions*`, `/v2/wallet/*`, `/v2/users/*`, `/v2/heartbeat*`, `/v2/sub_accounts`. **Never use these in this repo.**

### Not found (404, plain text "Not Found")
`/v2/history/funding`, `/v2/spot_prices`, `/v2/expiries`, `/v2/options/expiries`, `/v2/history/settlements`. For settlement prices, use
`/v2/products?states=expired` and read `settlement_price` [documented; field present in the product schema].

## Rate limits [documented; only partly verified]
- Fixed **5-minute window**, default **20000 units** per window, **per IP** for unauthenticated requests.
- Weight 3: Get Products, Get Orderbook, Get Tickers, OHLC Candles. Everything else public costs 1.
- When over the limit you get HTTP **429** with header `X-RATE-LIMIT-RESET` = ms until reset. No other rate headers were observed on normal responses.
- About 100 requests during testing used about 280 units, well within limits. Keep the scripts' small sleep (200 ms) between pages.

## Error format
- Validation: HTTP 400 `{"success":false,"error":{"code":"bad_schema","context":{"schema_errors":[{"code":"validation_error","message":"Allowed values are ...","param":"resolution"}]}}}`
  (the `message` lists the allowed values, which makes it handy for discovery).
- Unknown contract: 400 `{"error":{"code":"invalid_contract"},"success":false}`.
- Some endpoints return a string error: 400 `{"error":"Invalid date format. Expected format: DD-MM-YYYY","success":false}`.
- Auth: 401 `{"error":"unauthorized","success":false}`. Unknown route: 404 plain `Not Found`.
- So `error` can be an object **or** a string. Always check `success`.
