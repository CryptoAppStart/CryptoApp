# Delta Exchange public WebSocket: detailed reference

Everything here was **verified live without auth on 2026-11-25** (India in full; Global spot-checked) unless marked
**[not verified]**. The WebSocket section of https://docs.delta.exchange could not be fetched (the page is truncated), so everything below is **observed behaviour**.

| Host | URL |
|---|---|
| India | `wss://socket.india.delta.exchange` |
| Global | `wss://socket.delta.exchange` (verified: v2/ticker, all_trades, mark_price, candlestick_1m, l2_updates, funding_rate with `BTCUSDT`) |

## Protocol

```json
{"type":"subscribe","payload":{"channels":[{"name":"v2/ticker","symbols":["BTCUSD","ETHUSD"]},{"name":"announcements"}]}}
{"type":"unsubscribe","payload":{"channels":[{"name":"l2_updates","symbols":["ETHUSD"]}]}}
{"type":"unsubscribe","payload":{"channels":[{"name":"l2_updates"}]}}      // no symbols = drop the whole channel
{"type":"enable_heartbeat"}      // server then sends {"type":"heartbeat","ts_origin":µs,"ts_publish":µs} every ~3-5 s
{"type":"ping"}                  // server replies {"type":"pong"}
```

- Ack: `{"type":"subscriptions","channels":[...]}` echoes what you asked for. **An invalid channel does not error at the top level.** It shows up inside the
  ack as `{"name":"bogus_channel","error":"subscription forbidden on this invalid channel"}`. An **unknown symbol is acked silently** and then sends nothing.
- Unsubscribe ack: `{"type":"unsubscribed","channels":[...]}`.
- Symbol wildcard `"all"` works for `v2/ticker` (about 240 msgs/s, every product) and `mark_price` (about 600 msgs/s). Use it sparingly.
- Heartbeat: turn it on and reconnect if nothing arrives for about 35 s. Whether the server drops idle connections without heartbeat is **[not verified]**.
- Connection and subscription limits: **[not verified / undocumented here]**.
- All WebSocket times are **microseconds**. Prices are mostly strings, as in REST. Exceptions are noted below.

## Channels (symbols from India; Global uses `BTCUSDT` etc.)

| channel | symbols | observed rate | message `type` | notes |
|---|---|---|---|---|
| `v2/ticker` | product symbols or `all` | about 1 per 1-5 s per symbol | `v2/ticker` | Same fields as REST `/v2/tickers/{sym}` plus `type` |
| `all_trades` | product symbols | several per second (BTCUSD) | first `all_trades_snapshot`, then `all_trades` | see below |
| `l2_orderbook` | product symbols | about 1 per 2-3 s | `l2_orderbook` | **Full book** each time (about 240 KB for BTCUSD) |
| `l2_updates` | product symbols | about 3 per second | `l2_updates` | Snapshot plus incremental, with sequence and checksum. Preferred |
| `mark_price` | **`MARK:<sym>`** or `all` | about 0.5 per second | `mark_price` | |
| `candlestick_<res>` | product symbols, also `MARK:<sym>` | about 1.5 per second | `candlestick_<res>` | Live in-progress candle |
| `funding_rate` | perp symbols | about every 30-60 s | `funding_rate` | |
| `spot_price` | index symbol (`.DEXBTUSD`) | about 3 per second | `spot_price` | `{price (number), symbol}` |
| `v2/spot_price` | index symbol | about 1 per second | `v2/spot_price` | compact `{p, s}` |
| `system_status` | none | snapshot on subscribe | `system_status` | `{event:"snapshot", status:"live", maintenance_*}` |
| `announcements` | none | event driven (none seen in testing) | `announcements` | acked OK |
| `product_updates` | none | event driven (none seen in testing) | `product_updates` | acked OK |

Candlestick resolutions verified on WebSocket: `5s`, `1m`, `1d`, `12h`. The rest (`3m 5m 15m 30m 1h 2h 4h 6h 1w`) were **[not verified]** but follow the same naming.

### Message shapes

**all_trades_snapshot** (once after subscribe; recent trades, newest first):
```json
{"type":"all_trades_snapshot","symbol":"BTCUSD","trades":[{"buyer_role":"maker","seller_role":"taker","price":"58631.5","size":15,"timestamp":1795610779366060}, ...]}
```
For spot (`BTC_INR`) the snapshot's `price` and `size` are **numbers** (e.g. `6014015`, `6.6e-05`), while for perps `price` is a string.

**all_trades**:
```json
{"type":"all_trades","symbol":"BTCUSD","product_id":27,"price":"58631.5","size":2,"timestamp":1795610780282535,"buyer_role":"maker","seller_role":"taker"}
```
`buyer_role:"taker"` means an aggressive buy. `size` is in contracts (0.001 BTC each for India BTCUSD).

**l2_updates**:
```json
{"type":"l2_updates","action":"snapshot","symbol":"BTCUSD","asks":[["58664.0","2487"],...],"bids":[["58663.5","4583"],...],"sequence_no":11378884,"cs":4087952634,"timestamp":1795610772377388,"spot_index":".DEXBTUSD"}
{"type":"l2_updates","action":"update","symbol":"BTCUSD","asks":[["58700.0","143"]],"bids":[],"sequence_no":11609804,"cs":2516772308,"timestamp":1795610764083821}
```
Levels are `[price, size]` strings. Size `"0"` means delete the level. `sequence_no` goes up by 1 per message per symbol. If you see a gap, resubscribe to get a fresh
snapshot. `cs` is a checksum of the book (the exact algorithm is **[not verified]**). The snapshot is the full book (about 2000 levels a side).

**l2_orderbook**: `{"type":"l2_orderbook","symbol":..,"buy":[{"limit_price":"58655.0","size":685,"depth":"685"},...],"sell":[...], ...}`. Note the key is
**`limit_price`** here, while REST uses `price`.

**mark_price**:
```json
{"type":"mark_price","symbol":"MARK:BTCUSD","product_id":27,"price":"58653.76764195","timestamp":1795610706022659,"best_bid":"58658","best_ask":"58658.5","bid_qty":"3432","ask_qty":"6730","annualized_basis":"-0.44","price_band":{"upper_limit":"61595.1","lower_limit":"55728.9"},"delta":null,"gamma":null,"theta":null,"vega":null,"rho":null,"spot":null}
```

**candlestick_1m** (pushed on every trade, for the candle that is still forming):
```json
{"type":"candlestick_1m","symbol":"BTCUSD","resolution":"1m","open":58676.5,"high":58676.5,"low":58655.0,"close":58655.0,"volume":812.0,"candle_start_time":1795610700000000,"last_updated":1795610705738693,"timestamp":1795610705738693,"sUID":"BTCUSD_#_BTCUSD_#_1"}
```
A candle is final once a message with a newer `candle_start_time` arrives. `MARK:` candles have no `volume`.

**funding_rate**:
```json
{"type":"funding_rate","symbol":"BTCUSD","product_id":27,"funding_rate":0.007261,"funding_rate_8h":0.007261,"predicted_funding_rate":0.007261,"predicted_funding_rate_8h":0.007261,"funding_interval":28800,"next_funding_realization":1795622400000000,"timestamp":1795610667339821}
```
Here `funding_rate` is a **number** (in REST tickers it is a string). `funding_interval` is in seconds (8h). `next_funding_realization` is in µs.

**v2/ticker**: same as REST ticker (`mark_price`, `spot_price`, `quotes`, `oi`, `funding_rate`, `greeks`, ...) plus `"type":"v2/ticker"`.

## Private channels (need auth; do not use)
`orders`, `positions`, `margins`, `user_trades`, `v2/user_trades`, `portfolio_margins`, `mmp_trigger`. These were not tested.
