"""Linux process and SQLite safeguards. No network or service changes on import."""

import os
import resource
import shutil
import socket
import stat
import time
from pathlib import Path

MIB = 1024 * 1024
MIN_FREE = 512 * MIB
WAL_WARN = 2 * MIB
WAL_STOP = 32 * MIB
STATE_STOP = 128 * MIB
RSS_WARN = 64 * MIB


class StorageLimit(RuntimeError):
    """Operator intervention is preferable to a disk-full restart loop."""


def private_state(path):
    """Reject unsafe files before SQLite or the writer lock can follow them."""
    if path.is_symlink() or not path.is_dir():
        return False
    directory = path.stat()
    if directory.st_uid != os.geteuid() or stat.S_IMODE(directory.st_mode) != 0o700:
        return False
    for name in ("collector.lock", "candles.sqlite3", "candles.sqlite3-wal",
                 "candles.sqlite3-shm", "candles.sqlite3-journal"):
        try:
            info = (path / name).lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.geteuid() or info.st_mode & 0o077):
            return False
    return True


def storage(path):
    def size(suffix):
        try:
            return Path(str(path) + suffix).stat().st_size
        except FileNotFoundError:
            return 0

    db, wal, shm = size(""), size("-wal"), size("-shm")
    free = shutil.disk_usage(path.parent).free
    return {"db_bytes": db, "wal_bytes": wal, "shm_bytes": shm,
            "free_bytes": free, "wal_warning": wal > WAL_WARN,
            "blocked": free < MIN_FREE or wal >= WAL_STOP or db + wal + shm >= STATE_STOP}


def check_space(path):
    space = storage(path)
    if space["blocked"]:
        raise StorageLimit("storage safety threshold reached")
    return space


def resources(db, path):
    # PASSIVE never waits for readers to relinquish their snapshot.
    _, frames, done = db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
    usage = resource.getrusage(resource.RUSAGE_SELF)
    peak = usage.ru_maxrss * 1024  # Linux KiB
    try:
        rss = int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, IndexError, ValueError):
        rss = peak
    return dict(check_space(path), rss_bytes=rss, checkpoint_pending=max(0, frames - done),
                peak_rss_bytes=peak, cpu_seconds=round(time.process_time(), 3))


def notify(message):
    """Only the collector loop feeds the watchdog. A wedged writer must time out."""
    address = os.getenv("NOTIFY_SOCKET")
    if address:
        if address.startswith("@"):
            address = "\0" + address[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1)
            sock.sendto(message.encode("ascii"), address)
