#!/usr/bin/env bash
# Runs ON THE SERVER. Updates ~/cryptoapp to the latest `main` from GitHub and restarts the chart service.
# Static web and optional collector source only. Exclude the portfolio UI and backend.
#   First-time setup and every later deploy:  bash ~/cryptoapp/deploy/server-update.sh
#   (or from a dev machine:                   ./deploy/deploy.ps1)
set -euo pipefail
REPO="git@github.com:CryptoAppStart/CryptoApp.git"   # pulled with the server's read-only deploy key
BRANCH="main"
DIR="$HOME/cryptoapp"
# Non-cone patterns let us exclude a subdirectory of web/. Set these before
# materializing the incoming tree, including on older web-only checkouts.
PATHS=('/web/' '!/web/long-only/' '/deploy/' '/market_data/')

if [ ! -d "$DIR/.git" ]; then
  echo "First-time clone into $DIR (shallow, sparse) ..."
  [ -e "$DIR" ] && mv "$DIR" "$DIR.pre-git.$(date +%s)"
  git clone --quiet --depth 1 --filter=blob:none --sparse --branch "$BRANCH" "$REPO" "$DIR"
fi

cd "$DIR"
old=$(git rev-parse --short HEAD)
git fetch --quiet --depth 1 origin "$BRANCH"
new=$(git rev-parse FETCH_HEAD)

git sparse-checkout set --no-cone "${PATHS[@]}"
git reset --quiet --hard "$new"
# Stop if stale or untracked portfolio assets survived a previous checkout.
if [ -e web/long-only ] || [ -e long_only ]; then
  echo "Unexpected Long Only files in the static deployment" >&2
  exit 1
fi
grep -Fqx 'ExecStart=/usr/bin/python3 -m http.server 8050 --bind 127.0.0.1 --directory web' deploy/cryptoapp-chart.service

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
echo "$(git rev-parse --short HEAD) $(git log -1 --format='%cI %s')" > DEPLOYED
echo "Deployed $BRANCH: $old -> $(git rev-parse --short HEAD) ($(git log -1 --format='%s'))"
command -v tailscale >/dev/null && (tailscale serve status 2>/dev/null | grep -m1 https || echo "tailscale serve: not configured") || true
echo "checkout size: $(du -sh "$DIR" | cut -f1) (.git $(du -sh "$DIR/.git" | cut -f1))"
