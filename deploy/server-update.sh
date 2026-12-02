#!/usr/bin/env bash
# Runs ON THE SERVER. Updates ~/cryptoapp to the latest `main` from GitHub and restarts the chart service.
# The checkout is shallow (latest commit only), partial (no unneeded file contents) and sparse (web/, deploy/ and
# long_only/ only), so the server never downloads the whole repo or its history, however large it gets.
#   First-time setup and every later deploy:  bash ~/cryptoapp/deploy/server-update.sh
#   (or from a dev machine:                   ./deploy/deploy.ps1)
set -euo pipefail
REPO="git@github.com:CryptoAppStart/CryptoApp.git"   # pulled with the server's read-only deploy key
BRANCH="main"
DIR="$HOME/cryptoapp"
PATHS=(web deploy long_only)                                 # the only folders the server needs

if [ ! -d "$DIR/.git" ]; then
  echo "First-time clone into $DIR (shallow, sparse) ..."
  [ -e "$DIR" ] && mv "$DIR" "$DIR.pre-git.$(date +%s)"
  git clone --quiet --depth 1 --filter=blob:none --sparse --branch "$BRANCH" "$REPO" "$DIR"
  git -C "$DIR" sparse-checkout set "${PATHS[@]}"
fi

cd "$DIR"
old=$(git rev-parse --short HEAD)
git fetch --quiet --depth 1 origin "$BRANCH"
new=$(git rev-parse FETCH_HEAD)

# Prepare the runtime before switching the currently served checkout.
if git cat-file -e "$new:long_only/requirements.txt" 2>/dev/null; then
  if [ ! -x .venv/bin/python ] || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    if ! /usr/bin/python3 -m venv .venv; then
      sudo dnf install -y -q python3-pip
      /usr/bin/python3 -m venv .venv
    fi
  fi
  git show "$new:long_only/requirements.txt" | .venv/bin/python -m pip install --disable-pip-version-check -q -r /dev/stdin
fi

git reset --quiet --hard "$new"                   # deploy exactly what is on GitHub
git sparse-checkout set "${PATHS[@]}"
if [ -f long_only/requirements.txt ]; then
  .venv/bin/python -c 'import sqlite3; import long_only.server; assert sqlite3.connect(":memory:").execute("SELECT json_valid(1)").fetchone()[0]'
fi

# Reinstall the unit only if it changed, then restart.
if ! cmp -s deploy/cryptoapp-chart.service /etc/systemd/system/cryptoapp-chart.service; then
  sudo cp deploy/cryptoapp-chart.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable cryptoapp-chart >/dev/null 2>&1
fi
sudo systemctl restart cryptoapp-chart
sleep 2

echo "service: $(systemctl is-active cryptoapp-chart)"
curl --fail --silent --show-error -o /dev/null -w "local HTTP %{http_code}\n" http://127.0.0.1:8050/
if [ -f long_only/requirements.txt ]; then
  curl --fail --silent --show-error --retry 5 --retry-delay 2 http://127.0.0.1:8050/api/long-only/health
  printf '\n'
fi
echo "$(git rev-parse --short HEAD) $(git log -1 --format='%cI %s')" > DEPLOYED
echo "Deployed $BRANCH: $old -> $(git rev-parse --short HEAD) ($(git log -1 --format='%s'))"
command -v tailscale >/dev/null && (tailscale serve status 2>/dev/null | grep -m1 https || echo "tailscale serve: not configured") || true
echo "checkout size: $(du -sh "$DIR" | cut -f1) (.git $(du -sh "$DIR/.git" | cut -f1))"
