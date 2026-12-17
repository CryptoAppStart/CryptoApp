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
from .operations import StorageLimit, check_space, private_state, storage
from .store import Reader, Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("collect", "health"))
    parser.add_argument("--state", type=Path, default=Path("/var/lib/cryptoapp-market-data"))
    args = parser.parse_args()
    state = args.state.absolute()
    db = state / "candles.sqlite3"
    if args.command == "health":
        with Reader(db) as reader:
            data = reader.health(time.time())
        data["current_storage"] = storage(db)
        if data["current_storage"]["blocked"]:
            data["status"] = "storage_blocked"
        print(json.dumps(data))
        return 0 if data["status"] == "ok" else 1

    if os.getenv("DELTA_COLLECTION_AND_RETENTION_APPROVED") != "yes":
        parser.error("live collection and storage require documented permission")
    requested = universe(os.getenv("DELTA_SYMBOLS", DEFAULT))
    if not state.is_dir() or state.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("pre-create a private writable state directory outside the checkout")
    if not private_state(state):
        parser.error("state directory must be private and owned by the service user")
    check_space(db)
    os.umask(0o077)
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    fd = os.open(state / "collector.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(Store(db)) as store:
            if store.db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise StorageLimit("database failed quick_check")
            Collector(store, requested).run(stop)
    return 0


if __name__ == "__main__":
    logging.basicConfig(format="%(message)s", level=logging.INFO)
    logging.getLogger("websockets").setLevel(logging.CRITICAL)
    try:
        raise SystemExit(main())
    except StorageLimit as exc:
        log("safety_stop", reason=str(exc))
        raise SystemExit(78)
    except Exception as exc:  # noqa: BLE001 - suppress credential-bearing exception strings
        log("fatal", error=type(exc).__name__)
        raise SystemExit(1)
