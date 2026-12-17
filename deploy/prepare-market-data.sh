#!/usr/bin/env bash
# Optional, unprivileged build. Independent of chart deploy and collector activation.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
[[ $# == 2 && $1 =~ ^[0-9a-f]{40}$ && $2 == /* ]] || exit 2
test "$(git rev-parse HEAD)" = "$1"
test ! -e long_only && test ! -e web/long-only || exit 1
# Do not run pip as root. Use a private staging path outside the Git checkout.
test "$(id -u)" != 0
out=$2
[[ "$(realpath -m "$out")/" != "$PWD/"* ]] || exit 1
if [[ -e $out || -L $out ]]; then
    test ! -L "$out"
    test "$(cat "$out/REVISION")" = "$1"
    (
        cd "$out"
        test -z "$(find . ! -type f ! -type d -print -quit)"
        find . -type f ! -path ./CONTENTS -printf '%P\0' | LC_ALL=C sort -z | xargs -0 sha256sum | cmp - CONTENTS
        sha256sum CONTENTS
    )
    exit 0
fi
tmp=$(mktemp -d "$(dirname "$out")/.build.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
mkdir "$tmp/market_data"
while read -r name; do
    [[ $name =~ ^market_data/[A-Za-z0-9_.-]+$ ]] || continue
    git show "$1:$name" > "$tmp/$name"
done < <(git show "$1:deploy/release-files.txt")
git show "$1:deploy/cryptoapp-market-data.service" > "$tmp/cryptoapp-market-data.service"
git show "$1:deploy/market-data.lock" > "$tmp/locked.txt"
test "$(head -1 "$tmp/locked.txt" | cut -d" " -f1)" = "$(cat "$tmp/market_data/requirements.txt")"
python3 -m venv "$tmp/venv"
# Target a pure-Python wheel in a private vendor directory. No executable entrypoints used.
"$tmp/venv/bin/python" -m pip install --disable-pip-version-check --no-cache-dir --no-deps \
    --only-binary=:all: --implementation py --require-hashes --no-compile \
    --target "$tmp/vendor" -r "$tmp/locked.txt"
(
    cd "$tmp"
    if [[ -d vendor/bin ]]; then mv vendor/bin unused-entry-points; fi
    PYTHONPATH="$tmp/vendor" venv/bin/python -B -s -c 'import market_data.collector, sqlite3, websockets; assert sqlite3.sqlite_version_info >= (3, 24, 0) and websockets.__version__ == "15.0.1"'
    printf '%s\n' "$1" > REVISION
    find market_data vendor cryptoapp-market-data.service REVISION -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > CONTENTS
)
mkdir "$tmp/build"
mv "$tmp"/{market_data,vendor,cryptoapp-market-data.service,REVISION,CONTENTS} "$tmp/build/"
mv -T "$tmp/build" "$out"
(cd "$out"; sha256sum CONTENTS)
