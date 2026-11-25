# Deploys the live chart (web/) to the CryptoApp server and (re)starts it. Needs a working `ssh cryptoapp`.
# Usage (from the repo root):  ./deploy/deploy.ps1
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

Write-Host "Packing web/ and deploy/ ..."
$tgz = Join-Path ([IO.Path]::GetTempPath()) "cryptoapp-deploy.tgz"
tar -czf $tgz web deploy
scp -q $tgz cryptoapp:/tmp/cryptoapp-deploy.tgz
Remove-Item $tgz

Write-Host "Installing on server ..."
$remote = @'
set -e
mkdir -p ~/cryptoapp && rm -rf ~/cryptoapp/web && tar -xzf /tmp/cryptoapp-deploy.tgz -C ~/cryptoapp && rm /tmp/cryptoapp-deploy.tgz
cd ~/cryptoapp
sudo cp deploy/cryptoapp-chart.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cryptoapp-chart >/dev/null 2>&1
sudo systemctl restart cryptoapp-chart
sleep 4
systemctl is-active cryptoapp-chart
curl -s -o /dev/null -w "local HTTP %{http_code}\n" http://127.0.0.1:8050/
command -v tailscale >/dev/null && (tailscale serve status 2>/dev/null | grep -m1 https || echo "tailscale serve: not configured yet") || true
'@
$remote -replace "`r", '' | ssh cryptoapp "bash -s"
