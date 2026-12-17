"""Exact static releases for the existing Lightsail checkout. Never runs the collector."""

import argparse
import fcntl
import hashlib
import io
import os
import re
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

REPO = "https://github.com/CryptoAppStart/CryptoApp.git"
UNIT = Path("/etc/systemd/system/cryptoapp-chart.service")
MANIFEST = "deploy/release-files.txt"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(value):
    require(re.fullmatch("[0-9a-f]{40}", value), "full lowercase commit SHA required")
    return value


def git(directory, *args):
    return subprocess.check_output(["git", "--no-replace-objects", "-C", directory, *args],
                                   env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))


def revision(directory):
    return git(directory, "rev-parse", "HEAD").decode().strip()


def verify_main(expected):
    line = git(".", "ls-remote", "--exit-code", REPO, "refs/heads/main")
    require(line.decode().strip() == sha(expected) + "\trefs/heads/main", "GitHub main differs")


def manifest(directory, commit):
    """Only explicitly selected, regular, top-level files. Never follow Git symlinks."""
    require(revision(directory) == sha(commit), "unexpected candidate")
    files = git(directory, "show", commit + ":" + MANIFEST).decode().splitlines()
    require(files == sorted(set(files)) and MANIFEST in files, "invalid manifest")
    required = {"web/index.html", "web/app.js", "market_data/collector.py",
                "deploy/cryptoapp-chart.service", "deploy/release.py"}
    require(required.issubset(files), "incomplete package")
    tree = git(directory, "ls-tree", "-r", commit).decode().splitlines()
    modes = {row.split("\t", 1)[1]: row.split()[0] for row in tree}
    for name in files:
        require(re.fullmatch(r"(web|deploy|market_data)/[A-Za-z0-9_][A-Za-z0-9_.-]*", name)
                and not re.search("long[-_]only", name, re.I)
                and modes.get(name) in ("100644", "100755"), "unsafe entry: " + name)
    return files


def payload(directory, commit):
    return {name: git(directory, "cat-file", "blob", commit + ":" + name)
            for name in manifest(directory, commit)}


def package(directory, commit, output):
    files = payload(directory, commit)
    with tarfile.open(output, mode="x", format=tarfile.PAX_FORMAT,
                      pax_headers={"comment": commit}) as archive:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
    with tarfile.open(output) as archive:
        require(archive.pax_headers["comment"] == commit and archive.getnames() == list(files)
                and all(archive.extractfile(k).read() == v for k, v in files.items()), "bad tar")
    print(commit, len(files), "files, SHA256", hashlib.sha256(Path(output).read_bytes()).hexdigest())


def verify_checkout(path, commit, *, marker=True, exact=False):
    require(not path.is_symlink() and (path / ".git").is_dir()
            and not (path / ".git").is_symlink(), "expected standalone checkout")
    require(revision(path) == sha(commit), "unexpected installed revision")
    require(git(path, "branch", "--show-current").strip() == b"main", "wrong server branch")
    require(not git(path, "diff", "--no-ext-diff", "--name-only", "HEAD", "--"), "dirty tracked files")
    require(not git(path, "diff", "--cached", "--name-only", "HEAD", "--"), "dirty index")
    extra = git(path, "ls-files", "--others", "-z").split(b"\0")
    require(set(extra) <= ({b"", b"DEPLOYED"} if marker else {b""}), "unexpected untracked files")
    if marker:
        record = path / "DEPLOYED"
        require(not record.is_symlink(), "unsafe deployment marker")
        recorded = record.read_text().split()[0]
        require((recorded == commit if exact else len(recorded) >= 7 and commit.startswith(recorded)),
                "wrong deployment marker")
    require((path / "deploy/cryptoapp-chart.service").read_bytes() == UNIT.read_bytes(),
            "chart unit differs, separate review required")
    require(not any((path / k).exists() for k in ("long_only", "web/long-only")), "mixed runtime")
    if exact:
        files = payload(path, commit)
        expected = set(files) | ({"DEPLOYED"} if marker else set())
        actual = set()
        for item in path.iterdir():
            if item.name == ".git":
                continue
            require(not item.is_symlink(), "unsafe directory entry")
            if item.is_dir():
                require(item.name in ("web", "deploy", "market_data"), "unexpected directory")
                for f in item.iterdir():
                    require(f.is_file() and not f.is_symlink(), "unexpected package entry")
                    actual.add(str(f.relative_to(path)))
            else:
                actual.add(item.name)
        require(actual == expected, "unexpected package contents")
        for name, data in files.items():
            require((path / name).read_bytes() == data, "wrong file: " + name)
    else:
        # Old sparse checkouts can contain root documentation. Verify the entire served tree.
        web = git(path, "ls-tree", "-r", "--name-only", commit, "web").decode().splitlines()
        served = list((path / "web").rglob("*"))
        require(not (path / "web").is_symlink() and not any(p.is_symlink() for p in served),
                "unsafe web tree")
        require(sorted(str(p.relative_to(path)) for p in served if p.is_file()) == sorted(web),
                "unexpected old chart assets")
        for name in web:
            require((path / name).read_bytes() == git(path, "cat-file", "blob", commit + ":" + name),
                    "incorrect old chart assets")


def stage(path, commit):
    git(path.parent, "clone", "--quiet", "--depth=1", "--filter=blob:none", "--no-checkout",
        "--single-branch", "--branch", "main", REPO, str(path))
    files = manifest(path, commit)
    git(path, "sparse-checkout", "set", "--no-cone", *("/" + f for f in files))
    git(path, "read-tree", "-mu", "HEAD")
    verify_checkout(path, commit, marker=False, exact=True)
    (path / "DEPLOYED").write_text(commit + "\n")


def verify_http(path):
    subprocess.run(["systemctl", "is-active", "--quiet", "cryptoapp-chart"], check=True)
    opener = build_opener(ProxyHandler({}))
    for asset in sorted((path / "web").iterdir()):
        if asset.suffix not in (".html", ".mjs", ".js", ".css", ".svg", ".webmanifest"):
            continue
        url = "http://127.0.0.1:8050/" + ("" if asset.name == "index.html" else asset.name)
        with opener.open(url, timeout=3) as response:
            require(response.status == 200 and response.url == url and
                    response.read(asset.stat().st_size + 1) == asset.read_bytes(),
                    "wrong HTTP response: " + asset.name)
            if asset.suffix == ".mjs":
                require("javascript" in response.headers.get_content_type(), "invalid module MIME")


def check_restart_permission():
    subprocess.run(["sudo", "-n", "-l", "systemctl", "restart", "cryptoapp-chart"],
                   check=True, stdout=subprocess.DEVNULL)


def restart(path):
    subprocess.run(["sudo", "-n", "systemctl", "restart", "cryptoapp-chart"], check=True)
    for attempt in range(10):
        try:
            verify_http(path)
            return
        except (OSError, RuntimeError, subprocess.CalledProcessError):
            if attempt == 9:
                raise
            time.sleep(1)


def release(home, previous, expected, rollback=False):
    """Directory swap with a retained known-good checkout. Run under the release lock."""
    sha(previous)
    sha(expected)
    live = home / "cryptoapp"
    require(live.is_dir() and not live.is_symlink(), "missing original deployment")
    old = revision(live)
    vault = home / ".cryptoapp-previous"
    if not rollback:
        verify_main(expected)
    if old == expected:
        verify_checkout(live, expected, exact=not rollback or (live / MANIFEST).exists())
        verify_http(live)
        print("Already verified", expected)
        return
    require(old == previous, "live revision changed")
    verify_checkout(live, previous, exact=(live / MANIFEST).exists())
    verify_http(live)
    check_restart_permission()
    vault.mkdir(mode=0o700, exist_ok=True)
    require(not vault.is_symlink() and vault.stat().st_uid == os.getuid()
            and not vault.stat().st_mode & 0o077, "unsafe rollback directory")
    backup = vault / previous
    require(not backup.exists() and not backup.is_symlink(), "backup already exists, review it")
    with tempfile.TemporaryDirectory(dir=home, prefix=".cryptoapp-stage-") as folder:
        # A previously retained exact SHA can be safely re-applied after rollback.
        if rollback or (vault / expected).exists():
            incoming = vault / expected
            verify_checkout(incoming, expected, exact=not rollback or (incoming / MANIFEST).exists())
        else:
            incoming = Path(folder) / "candidate"
            stage(incoming, expected)
        if not rollback:
            verify_main(expected)
        verify_checkout(live, previous, exact=(live / MANIFEST).exists())
        live.rename(backup)
        try:
            incoming.rename(live)
            restart(live)
            verify_checkout(live, expected, exact=not rollback or (live / MANIFEST).exists())
            if not rollback:
                verify_main(expected)
        except BaseException:
            if live.exists():
                live.rename(incoming)
            backup.rename(live)
            restart(live)
            verify_checkout(live, previous, exact=(live / MANIFEST).exists())
            raise
    print("Deployed main:", previous, "->", expected)
    print("service: active, local HTTP 200, served bytes verified")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("package")
    build.add_argument("commit")
    build.add_argument("output")
    for name in ("apply", "rollback"):
        job = commands.add_parser(name)
        job.add_argument("previous")
        job.add_argument("expected")
    args = parser.parse_args()
    if args.action == "package":
        package(Path.cwd(), args.commit, args.output)
    else:
        home = Path.home()
        with (home / ".cryptoapp-release.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release(home, args.previous, args.expected, args.action == "rollback")


if __name__ == "__main__":
    main()
