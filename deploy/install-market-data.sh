#!/usr/bin/env bash
# Independent, explicitly authorized installation from a reviewed offline build.
# Refuse switching a running service. No operator environment is created here.
set -euo pipefail
[[ $# == 3 && $1 =~ ^[0-9a-f]{40}$ && $2 == /* && $3 =~ ^[0-9a-f]{64}$ ]] || exit 2
exec 9>"$HOME/.cryptoapp-release.lock"
flock -n 9
cd "$(dirname "$0")/.."
test "$(git rev-parse HEAD)" = "$1"
test "$(cat DEPLOYED)" = "$1"
test "$(git branch --show-current)" = main
test ! -e long_only && test ! -e web/long-only || exit 1
unit=cryptoapp-market-data.service
account=cryptoapp-market-data
root=/opt/cryptoapp/market-data
release=$root/$1
check_build() (
    cd "$1"
    test "$(cat REVISION)" = "$2"
    printf '%s  CONTENTS\n' "$3" | sha256sum --check --status
    test -z "$(find . ! -type f ! -type d -print -quit)"
    find . -type f ! -path ./CONTENTS -printf '%P\0' | LC_ALL=C sort -z | xargs -0 sha256sum | cmp - CONTENTS
)
check_build "$2" "$1" "$3"
git show "$1:deploy/$unit" | cmp - "$2/$unit"
if [[ -e $release ]]; then
    test ! -L "$release"
    check_build "$release" "$1" "$3"
    test -z "$(find "$release" \( ! -user root -o -perm /022 \) -print -quit)"
fi
if [[ $(readlink "$root/current" || :) == "$1" ]] && cmp -s "$release/$unit" "/etc/systemd/system/$unit"; then
    if [[ $(systemctl show "$unit" -p NeedDaemonReload --value) == yes ]]; then
        sudo -n systemctl daemon-reload
    fi
    echo "Collector files already installed at $1"
    exit 0
fi
case "$(systemctl show "$unit" -p ActiveState --value)" in
    inactive|failed) ;;
    *) echo "Collector must be inactive before changing its installation" >&2; exit 1 ;;
esac
if ! id -u "$account" >/dev/null 2>&1; then
    sudo -n useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /sbin/nologin "$account"
fi
test "$(id -gn "$account")" = "$account"
test "$(id -u "$account")" -ne 0
test "$(getent passwd "$account" | cut -d: -f7)" = /sbin/nologin
sudo -n install -d -o root -g root -m 0755 /opt/cryptoapp "$root"
if [[ ! -e $release ]]; then
    stage=$(sudo -n mktemp -d "$root/.incoming.XXXXXXXX")
    sudo -n cp -R --no-dereference -- "$2/." "$stage/"
    sudo -n chown -hR root:root "$stage"
    sudo -n chmod -R u=rwX,go=rX "$stage"
    check_build "$stage" "$1" "$3"
    sudo -n mv -T "$stage" "$release"
fi
(cd "$release"; sudo -nu "$account" /usr/bin/env PYTHONPATH="$release/vendor" /usr/bin/python3 -B -s -c \
 'import market_data.collector, sqlite3, websockets; assert sqlite3.sqlite_version_info >= (3,24,0) and websockets.__version__ == "15.0.1"')
sudo -n ln -s "$1" "$root/.switch-$$"
sudo -n mv -Tf "$root/.switch-$$" "$root/current"
sudo -n install -o root -g root -m 0644 "$release/$unit" "/etc/systemd/system/$unit"
sudo -n systemctl daemon-reload
test "$(readlink "$root/current")" = "$1"
cmp "$release/$unit" "/etc/systemd/system/$unit"
echo "Installed $1. Collector was not started."
