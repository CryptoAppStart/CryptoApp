# Market Data Engine · Phase 1

This package owns Delta Exchange India trade OHLCV only. It has one public WebSocket, one
REST scheduler and one SQLite writer. It imports no trading code and has no order interface.
The existing web terminal still reads Delta directly. No browser changes or backend migration
are part of this phase.

## Collection is disabled by default

[Delta India Terms of Use](https://www.delta.exchange/terms-of-use), checked again 17 December
2026, extend content restrictions to API data, restrict automated gathering and derivative
works, and require prior written consent for non-personal, public or commercial use. No grant
covering this collector was verified. Establish permission covering continuous retrieval,
historical backfill, aggregation, retention, internal readers, sharing and backup policy before
enabling it. The environment acknowledgement records an operator decision. It cannot grant
permission. A public response alone does not resolve these restrictions.

The service requires an operator-managed /etc/cryptoapp-market-data.env and the CLI checks
DELTA_COLLECTION_AND_RETENTION_APPROVED for the literal value "yes" before creating storage
or making a request. No approval file ships here. No API keys or Basis credentials are needed.
DELTA_SYMBOLS defaults to BTCUSD,ETHUSD,SOLUSD,XRPUSD. Supply one to four distinct symbols.
The 15-minute paginated refresh intersects that list with live, operational, vanilla,
non-quanto perpetual futures. An ineligible symbol goes inactive, with no automatic substitute.

## Exchange evidence and limits

* [Historical candles](https://docs.delta.exchange/#get-historical-ohlc-candles) documents
  at most 2,000 per response. Requests use 1,500 or fewer, one-minute resolution, Unix
  seconds and an inclusive API end. The collector sorts, deduplicates, rejects conflicting
  duplicates, and excludes forming bars. No missing volume or prices are synthesized.
* [Rate limits](https://docs.delta.exchange/#rate-limits) specify a default 20,000 weighted
  units per five minutes. Public clients share an IP quota. REST starts are spaced at least
  350 ms apart, with a 429 cooldown from X-RATE-LIMIT-RESET in milliseconds. The usual
  reconciliation cost is four history calls per minute plus catalog checks and gap repairs.
* [WebSocket candlesticks](https://docs.delta.exchange/#candlesticks) use
  wss://public-socket.india.delta.exchange and the compact candlestick_1m schema.
  The documented 150 connection attempts per IP per five minutes is a connection limit.
  No maximum symbol count per subscription was verified. A single subscription with all
  four defaults was acknowledged and delivered decoded events for each. A 429 triggers
  a five-minute wait. Normal reconnect delays are 5–60 seconds.
* Development probes on 14 December 2026 found all four eligible. Three one-minute
  bars with volume were returned per symbol in each sampled window at seven and fifteen
  days ago. This checks availability at the boundaries only. Continuous coverage, future
  availability and storage rights are unverified. No probe data was saved to a database.

## Time, recovery and storage

Times are UTC bucket starts. Keep host time synchronized. A five-second close grace protects
the newest minute. The socket tracks one forming snapshot per market and queues a closed
minute only on an adjacent rollover. On a gap or reconnect it discards uncertain forming
state. Older updates cannot override newer snapshots. The rolling buffer holds 64 closed
bars. A dropped rollover is recoverable through REST. No open minute is written.

Every minute the writer reconciles the last three closed minutes per market with REST.
WebSocket rollovers remain flagged until confirmed. The default reader returns only confirmed
bars. Backfill runs on startup, after disconnect and every 15 minutes. It counts primary keys
within aligned windows, clipped to launch and retention, and re-fetches incomplete pages.
Newly listed instruments start at their first full minute. Durable rows are the recovery
checkpoint. Truly sparse periods stay visible as missing and are retried on later sweeps.

The database is /var/lib/cryptoapp-market-data/candles.sqlite3 on local disk. Systemd
owns state-directory creation for the service user with mode 0700. The CLI rejects an
in-checkout directory, exposed permissions or an unexpected owner. A process lock prevents
a second collector. WAL, FULL synchronization, a 2 MiB page cache, automatic checkpoints,
and a 2 MiB journal reuse target limit overhead. Long-running readers can still delay
checkpoints. Close readers promptly. No automated backup service is included.

| Series | Derivation | Window | Four-market row capacity |
| --- | --- | --- | ---: |
| 1m | Delta trade OHLCV | 7 days | 40,320 |
| 5m | Five consecutive, aligned 1m bars | 15 days | 17,280 |
| Higher | Complete UTC buckets on demand | Source-dependent | No additional rows |

The primary key is (symbol, step, t). A minute correction and any affected five-minute bar
commit together. For days 8–15, 1m pages are aggregated in memory and only 5m bars are
written. Chronological OHLC and summed volume use exchange units. There is no forward fill.
Retention deletes expired rows for all symbols at startup and each minute while running,
relative to the latest closed bucket. A stopped service cannot prune. Logical expiry does
not guarantee physical erasure of SQLite free pages, WAL contents or external snapshots.

## Read-only consumers

From a process with local access under the service account, use a short-lived connection.

```python
from market_data import Reader

def hourly(symbol, start, end):
    with Reader("/var/lib/cryptoapp-market-data/candles.sqlite3") as reader:
        return reader.read(symbol, 3600, start, end, limit=200)
```

The reader uses SQLite mode=ro, autocommit and query_only. Each read closes its cursor even
on an early page exit. Keep calls short and close the reader before doing network I/O.
Do not hold explicit transactions between requests. Results are ascending, wholly inside
[start, end), with a maximum page of 2,000. Continue at the last returned start plus the
requested interval. Setting confirmed_only=False explicitly allows closed WS observations
pending reconciliation. Periods must be whole minutes up to seven days. Multiples of 5m
use retained 5m history. Other periods use 1m history. Fixed periods align to the Unix
epoch except weekly bars, which start Monday at 00:00 UTC. Monthly bars are outside Phase 1.

DeltaOpenInterest and BasisDerivatives in providers.py are separate future contracts only.
Neither feeds candle storage. No MCP session or live OI/GEX integration is required.

## Operations and verification

SQLite health updates every 30 seconds. Journal health events report transitions and
five-minute summaries. The unit rate-limits the journal to 30 messages per minute
(subject to systemd’s free-space multiplier). Journal retention still follows host policy. The read-only command `python -m market_data health` prints the
snapshot, returning zero only for ok. A stale heartbeat after 90 seconds overrides cached
health. Review per-symbol age, missing and pending counts, lag in seconds, inactive
symbols, REST errors, catalog time, repair queue, disconnects and dropped rollovers.
A 35-second idle timeout and a 180-second silent-symbol timeout force reconnection.
Gaps, startup and quiet instruments can legitimately produce degraded status.
Logs omit request bodies, headers and exception text.

The independent unit has a 30% CPU quota, 80 MiB memory high watermark, 128 MiB ceiling
and 16-task limit. The existing chart unit and its start behavior are unchanged.
The sparse package includes market_data and excludes the Long Only Python and web
directories. Only the static chart service is managed by the chart updater.
The Long Only example unit stays outside the deployment package. The collector has no
dependency on that unit or its environment. The two writers reject each other's candle
schema even though both databases use schema version 1.

The collector uses its own non-login account with read-only code under
/opt/cryptoapp/market-data/current and private, owner-only state outside the checkout.
The optional prepare-market-data.sh uses a throwaway venv to prepare a hash-pinned
pure Python WebSocket dependency. A separate install-market-data.sh verifies a reviewed
build digest before switching the release. Neither script starts the service. The chart
updater does not install it. See docs/PHASE_1C.md in the source repository for the
release, approval, monitoring, validation and rollback procedure.

Health includes RSS, peak RSS, process CPU time, free bytes, database and WAL sizes and
pending checkpoint frames. A WAL over 2 MiB or RSS at 64 MiB degrades health. At less than
512 MiB free, 32 MiB WAL or 128 MiB combined database, WAL and SHM, the collector fails
closed before the next tick. No erasure is attempted. Thresholds are sampled, not quotas.
Start-up quick_check failure and storage limits exit 78. For these stops inspect the
journal immediately because the last durable heartbeat may still be visible. An unexpected
process failure or a 120-second writer stall triggers bounded systemd recovery. A degraded
upstream feed uses the existing backoff and repair schedule, without restarting the process.

Development validation uses synthetic fixtures only, with the dependency installed in a
development virtual environment. Run the engine suite from the repository root.
For full discovery including isolation and Long Only tests, install both packages'
requirements in a disposable test environment only.

```sh
python -m unittest discover -s tests -p 'test_market_data.py' -v
node --test tests/*.mjs
```

The design adapts cursor paging and end-exclusive ranges from Sonu long_only/delta.py,
bounded feed handling, close grace and reconnect repair from long_only/worker.py, and
WAL, composite candle keys and transactional updates from long_only/store.py at 1cdec2d.
No paper portfolio, strategy state, trading controls or shared database are included.
