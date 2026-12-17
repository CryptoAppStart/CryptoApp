#!/usr/bin/env bash
# Server entry point invoked by dispatch.sh with the reviewed release.py on stdin.
set -euo pipefail
umask 077
[[ $# == 4 && ( $1 == apply || $1 == rollback ) && $2 =~ ^[a-f0-9]{40}$ && $3 =~ ^[a-f0-9]{40}$ && $4 =~ ^[a-f0-9]{64}$ ]] || exit 2
cd "$HOME"
work=$(mktemp -d "$HOME/.cryptoapp-driver.XXXXXXXX")
trap "rm -f -- \"$work/release.py\"; rmdir -- \"$work\"" EXIT
cat > "$work/release.py"
printf "%s  %s\n" "$4" "$work/release.py" | sha256sum --check --status
python3 -I -B "$work/release.py" "$1" "$2" "$3"
