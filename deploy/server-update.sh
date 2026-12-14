#!/usr/bin/env bash
# Runs ON THE SERVER. Updates ~/cryptoapp to the latest `main` from GitHub and restarts the chart service.
# The checkout is shallow (latest commit only), partial (no unneeded file contents) and sparse (web/, market_data/ and
# deploy/ only), so the server never downloads the whole repo or its history, however large it gets.
#   First-time setup and every later deploy:  bash ~/cryptoapp/deploy/server-update.sh
#   (or from a dev machine:                   ./deploy/deploy.ps1)
set -euo pipefail
REPO="git@github.com:CryptoAppStart/CryptoApp.git"   # pulled with the server's read-only deploy key
BRANCH="main"
DIR="$HOME/cryptoapp"
PATHS=(web deploy market_data)  # Collector packaging only. Never activate it here.

if [ ! -d "$DIR/.git" ]; then
  echo "First-time clone into $DIR (shallow, sparse) ..."
  [ -e "$DIR" ] && mv "$DIR" "$DIR.pre-git.$(date +%s)"
  git clone --quiet --depth 1 --filter=blob:none --sparse --branch "$BRANCH" "$REPO" "$DIR"
  git -C "$DIR" sparse-checkout set "${PATHS[@]}"
fi

cd "$DIR"
old=$(git rev-parse --short HEAD)
git fetch --quiet --depth 1 origin "$BRANCH"
git reset --quiet --hard FETCH_HEAD                # deploy exactly what is on GitHub; local edits are discarded
git sparse-checkout set "${PATHS[@]}"
new=$(git rev-parse --short HEAD)
echo "$new $(git log -1 --format='%cI %s')" > DEPLOYED

# Reinstall the unit only if it changed, then restart.
if ! cmp -s deploy/cryptoapp-chart.service /etc/systemd/system/cryptoapp-chart.service; then
  sudo cp deploy/cryptoapp-chart.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable cryptoapp-chart >/dev/null 2>&1
fi
sudo systemctl restart cryptoapp-chart
sleep 2

echo "Deployed $BRANCH: $old -> $new ($(git log -1 --format='%s'))"
echo "service: $(systemctl is-active cryptoapp-chart)"
curl -s -o /dev/null -w "local HTTP %{http_code}\n" http://127.0.0.1:8050/
command -v tailscale >/dev/null && (tailscale serve status 2>/dev/null | grep -m1 https || echo "tailscale serve: not configured") || true
echo "checkout size: $(du -sh "$DIR" | cut -f1) (.git $(du -sh "$DIR/.git" | cut -f1))"
