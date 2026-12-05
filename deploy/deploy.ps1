# Deploys the live chart: the server pulls the latest `main` from GitHub (shallow, sparse) and restarts.
# What goes live is always what's on GitHub `main`, never local or unpushed edits.
# So: merge or push your change to `main` first, then run this from the repo root:  ./deploy/deploy.ps1
# Uses the Cloud SSH helper with LIGHTSAIL_KEY, or the local cryptoapp alias.
$ErrorActionPreference = 'Stop'

# Warn if local main has commits that aren't on GitHub yet, since they wouldn't be deployed.
git fetch -q origin main 2>$null
$ahead = git rev-list --count origin/main..main 2>$null
if ($ahead -and [int]$ahead -gt 0) { Write-Warning "Local main is $ahead commit(s) ahead of origin/main. Push first, or they won't be deployed." }

# The script lives in the server's checkout; on a brand-new server, bootstrap it from GitHub first.
$bootstrap = 'test -d ~/cryptoapp/.git || { command -v git >/dev/null || sudo dnf install -y -q git; ' +
             'git clone -q --depth 1 --filter=blob:none --sparse --branch main git@github.com:CryptoAppStart/CryptoApp.git /tmp/cryptoapp-bootstrap ' +
             '&& git -C /tmp/cryptoapp-bootstrap sparse-checkout set deploy && cp /tmp/cryptoapp-bootstrap/deploy/server-update.sh /tmp/ && rm -rf /tmp/cryptoapp-bootstrap ' +
             '&& bash /tmp/server-update.sh; exit; }; ' +
             'git -C ~/cryptoapp fetch --quiet --depth 1 origin main && ' +
             'git -C ~/cryptoapp show FETCH_HEAD:deploy/server-update.sh | bash'
if ($env:LIGHTSAIL_KEY) {
    bash (Join-Path $PSScriptRoot 'cloud-ssh.sh') $bootstrap
} else {
    ssh cryptoapp $bootstrap
}
exit $LASTEXITCODE
