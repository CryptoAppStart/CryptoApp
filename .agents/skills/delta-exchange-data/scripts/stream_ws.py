#!/usr/bin/env python3
"""Stream Delta Exchange public WebSocket channels to stdout or a JSONL file (no auth).

Needs:  pip install websocket-client
Auto-reconnects (and re-subscribes) if the socket drops or heartbeats stop.

Examples:
  python stream_ws.py --channel v2/ticker:BTCUSD --channel all_trades:BTCUSD --seconds 20
  python stream_ws.py --channel candlestick_1m:BTCUSD,ETHUSD --out candles.jsonl --seconds 300
  python stream_ws.py --host global --channel mark_price:MARK:BTCUSDT --seconds 10
  python stream_ws.py --channel announcements --channel system_status     # no symbols
Channel spec: NAME or NAME:SYM1,SYM2  (split on the FIRST colon, so MARK:BTCUSD is kept intact)
"""
import argparse, json, os, sys, time
import websocket  # websocket-client

HOSTS = {"india": "wss://socket.india.delta.exchange", "global": "wss://socket.delta.exchange"}
HEARTBEAT_TIMEOUT = 35  # seconds without any message (incl. heartbeat) -> reconnect


def parse_channel(spec):
    name, _, syms = spec.partition(":")
    ch = {"name": name}
    if syms:
        ch["symbols"] = [s for s in syms.split(",") if s]
    return ch


def run(url, channels, seconds, out, types):
    deadline = time.time() + seconds if seconds else None
    n = 0
    while deadline is None or time.time() < deadline:
        try:
            ws = websocket.create_connection(url, timeout=5)
            ws.send(json.dumps({"type": "enable_heartbeat"}))
            ws.send(json.dumps({"type": "subscribe", "payload": {"channels": channels}}))
            last = time.time()
            while deadline is None or time.time() < deadline:
                try:
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    if time.time() - last > HEARTBEAT_TIMEOUT:
                        raise ConnectionError("no heartbeat")
                    continue
                last = time.time()
                msg = json.loads(raw)
                t = msg.get("type")
                if t == "heartbeat":
                    continue
                if t == "subscriptions":
                    for c in msg.get("channels", []):
                        if "error" in c:
                            print(f"subscribe error: {c}", file=sys.stderr)
                    print(f"subscribed: {[c['name'] for c in msg.get('channels', [])]}", file=sys.stderr)
                    continue
                if types and t not in types:
                    continue
                msg["_recv_ts"] = time.time()
                try:
                    out.write(json.dumps(msg) + "\n")
                    out.flush()
                except OSError:  # output pipe closed (e.g. `| head`): stop, don't reconnect
                    ws.close()
                    return
                n += 1
            ws.close()
        except (ConnectionError, OSError, websocket.WebSocketException) as e:
            print(f"connection problem ({e}); reconnecting in 3s", file=sys.stderr)
            time.sleep(3)
    print(f"{n} messages written", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", choices=HOSTS, default="india")
    ap.add_argument("--channel", action="append", required=True, help="NAME or NAME:SYM1,SYM2 (repeatable)")
    ap.add_argument("--seconds", type=float, default=0, help="stop after N seconds (0 = run forever)")
    ap.add_argument("--out", help="append JSONL here (default stdout)")
    ap.add_argument("--types", help="comma list of message types to keep, e.g. all_trades,v2/ticker")
    a = ap.parse_args()
    channels = [parse_channel(c) for c in a.channel]
    types = set(a.types.split(",")) if a.types else None
    if a.out and os.path.dirname(a.out):
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
    out = open(a.out, "a", encoding="utf-8") if a.out else sys.stdout
    try:
        run(HOSTS[a.host], channels, a.seconds, out, types)
    except KeyboardInterrupt:
        pass
    finally:
        if a.out:
            out.close()


if __name__ == "__main__":
    main()
