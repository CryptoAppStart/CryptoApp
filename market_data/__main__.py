"""Linux collector and local, read-only health command."""

import argparse
import fcntl
import json
import logging
import os
import signal
import time
from contextlib import closing
from pathlib import Path
from threading import Event

from .collector import Collector, log
from .delta import DEFAULT, universe
from .store import Reader, Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("collect", "health"))
    parser.add_argument("--state", type=Path, default=Path("/var/lib/cryptoapp-market-data"))
    args = parser.parse_args()
    state = args.state.resolve()
    db = state / "candles.sqlite3"
    if args.command == "health":
        with closing(Reader(db)) as reader:
            data = reader.health(time.time())
        print(json.dumps(data))
        return 0 if data["status"] == "ok" else 1

    if os.getenv("DELTA_COLLECTION_AND_RETENTION_APPROVED") != "yes":
        parser.error("live collection and storage require documented permission")
    requested = universe(os.getenv("DELTA_SYMBOLS", DEFAULT))
    if not state.is_dir() or state.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("pre-create a private writable state directory outside the checkout")
    if state.stat().st_uid != os.geteuid() or state.stat().st_mode & 0o077 or db.is_symlink():
        parser.error("state directory must be private and owned by the service user")
    os.umask(0o077)
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with (state / "collector.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(Store(db)) as store:
            Collector(store, requested).run(stop)
    return 0


if __name__ == "__main__":
    logging.basicConfig(format="%(message)s", level=logging.INFO)
    logging.getLogger("websockets").setLevel(logging.CRITICAL)
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - suppress credential-bearing exception strings
        log("fatal", error=type(exc).__name__)
        raise SystemExit(1)
