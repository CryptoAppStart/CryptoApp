#!/usr/bin/env bash
# Separate opt-in dependency preparation. Does not install, enable or start a service.
set -euo pipefail
cd "$(dirname "$0")/.."
# An older updater on an existing sparse server may still select only web and deploy.
if [ "$(git config --bool core.sparseCheckout || true)" = true ]; then
    if [ -e long_only ] || [ -e web/long-only ]; then
        echo "Refusing collector preparation on a mixed sparse checkout" >&2
        exit 1
    fi
    if [ ! -d market_data ]; then
        if [ "$(git config --bool core.sparseCheckoutCone || true)" = true ]; then
            git sparse-checkout add market_data
        else
            git sparse-checkout add /market_data/
        fi
    fi
fi
test -f market_data/requirements.txt
python3 -m venv .market-data-venv
.market-data-venv/bin/python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r market_data/requirements.txt
.market-data-venv/bin/python -B -c 'import market_data.collector, sqlite3; assert sqlite3.sqlite_version_info >= (3, 24, 0)'
