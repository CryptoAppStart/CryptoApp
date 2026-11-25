#!/usr/bin/env python3
"""Fetch Delta Exchange OHLC candles over any date range (public API, no auth).

Pages through /v2/history/candles (max 4000 rows per request), de-duplicates,
sorts oldest-first and writes CSV or JSON. Standard library only.

Examples:
  python fetch_candles.py --symbol BTCUSD --resolution 5m --days 1 --out btc_5m.csv
  python fetch_candles.py --symbol MARK:BTCUSD --resolution 1h --start 2026-11-01 --end 2026-11-20 --out mark.json
  python fetch_candles.py --host global --symbol BTCUSDT --resolution 1d --days 30
"""
import argparse, csv, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

HOSTS = {"india": "https://api.india.delta.exchange", "global": "https://api.delta.exchange"}
RES_SECONDS = {"5s": 5, "1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
               "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600, "1d": 86400, "1w": 604800}
MAX_ROWS = 4000  # observed server cap per request


def parse_time(s):
    """Unix seconds, or an ISO date/datetime (treated as UTC if no offset)."""
    if s.isdigit():
        return int(s)
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def get_json(url, tries=5):
    req = urllib.request.Request(url, headers={"User-Agent": "cryptoapp-data/1.0", "Accept": "application/json"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:  # rate limited: header gives ms until reset
                wait = int(e.headers.get("X-RATE-LIMIT-RESET", "1000")) / 1000 + 0.5
                print(f"429 rate limited, sleeping {wait:.1f}s", file=sys.stderr)
                time.sleep(wait)
                continue
            body = e.read().decode("utf-8", "replace")
            raise SystemExit(f"HTTP {e.code} for {url}: {body[:300]}")
        except urllib.error.URLError as e:
            if attempt == tries - 1:
                raise
            time.sleep(2 ** attempt)
    raise SystemExit("gave up after retries")


def fetch(host, symbol, resolution, start, end, pause=0.2):
    step = RES_SECONDS[resolution]
    window = step * MAX_ROWS
    rows = {}
    t = start
    while t < end:
        chunk_end = min(t + window, end)
        q = urllib.parse.urlencode({"symbol": symbol, "resolution": resolution, "start": t, "end": chunk_end})
        data = get_json(f"{HOSTS[host]}/v2/history/candles?{q}")
        if not data.get("success"):
            raise SystemExit(f"API error: {data}")
        for c in data["result"]:
            rows[c["time"]] = c
        print(f"{datetime.fromtimestamp(t, timezone.utc):%Y-%m-%d %H:%M} -> "
              f"{datetime.fromtimestamp(chunk_end, timezone.utc):%Y-%m-%d %H:%M}: {len(data['result'])} rows",
              file=sys.stderr)
        t = chunk_end
        time.sleep(pause)
    return [rows[k] for k in sorted(rows) if start <= k < end]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", choices=HOSTS, default="india")
    ap.add_argument("--symbol", required=True, help="BTCUSD, BTC_INR, MARK:BTCUSD, OI:BTCUSD, FUNDING:BTCUSD, .DEXBTUSD ...")
    ap.add_argument("--resolution", choices=RES_SECONDS, default="1h")
    ap.add_argument("--start", help="unix seconds or ISO date (UTC)")
    ap.add_argument("--end", help="unix seconds or ISO date (UTC); default now")
    ap.add_argument("--days", type=float, help="instead of --start: this many days before --end")
    ap.add_argument("--out", help="output .csv or .json (default: CSV to stdout)")
    a = ap.parse_args()

    end = parse_time(a.end) if a.end else int(time.time())
    if a.start:
        start = parse_time(a.start)
    elif a.days:
        start = end - int(a.days * 86400)
    else:
        ap.error("give --start or --days")

    rows = fetch(a.host, a.symbol, a.resolution, start, end)
    for r in rows:
        r["datetime_utc"] = datetime.fromtimestamp(r["time"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    fields = ["time", "datetime_utc", "open", "high", "low", "close", "volume"]
    if a.out and os.path.dirname(a.out):
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
    if a.out and a.out.lower().endswith(".json"):
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(rows, f, indent=1)
    else:
        f = open(a.out, "w", newline="", encoding="utf-8") if a.out else sys.stdout
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        if a.out:
            f.close()
    print(f"{len(rows)} candles {a.symbol} {a.resolution} written to {a.out or 'stdout'}", file=sys.stderr)


if __name__ == "__main__":
    main()
