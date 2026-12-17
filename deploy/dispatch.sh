#!/usr/bin/env bash
# Client side. Use only after the independent deployment approval.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $# == 3 && ( $1 == apply || $1 == rollback ) && $2 =~ ^[a-f0-9]{40}$ && $3 =~ ^[a-f0-9]{40}$ ]] || exit 2
reviewed=$3
if [[ $1 == rollback ]]; then reviewed=$2; fi
test "$(git rev-parse HEAD)" = "$reviewed"
git diff --quiet "$reviewed" -- deploy

test -z "$(git status --porcelain --untracked-files=all)"
if [[ $1 == apply ]]; then
    test "$(git ls-remote --exit-code https://github.com/CryptoAppStart/CryptoApp.git refs/heads/main)" = "$3"$'\trefs/heads/main'
fi
# Transfer only the reviewed updater over stdin. The server independently clones GitHub main.
digest=$(git show "$reviewed":deploy/release.py | sha256sum | cut -d' ' -f1)
driver=$(git show "$reviewed":deploy/server-update.sh)
# Quote a literal command for the remote shell, including embedded single quotes.
quoted=${driver//\'/\'\\\'\'}
remote="bash -c '$quoted' -- $1 $2 $3 $digest"
if [[ -n ${LIGHTSAIL_KEY:-} ]]; then
    git show "$reviewed":deploy/release.py | bash deploy/cloud-ssh.sh "$remote"
else
    git show "$reviewed":deploy/release.py | ssh -T cryptoapp "$remote"
fi
