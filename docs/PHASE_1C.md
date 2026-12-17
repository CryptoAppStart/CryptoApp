# Phase 1D selective release and recovery procedure

This runbook retains its Phase 1C path for existing links. The release has one
parent, GitHub main at `0704c408ec3bd11055b89e25713b48e6ed54c65c`. Its reviewed
implementation source is Sonu at `6959fc9843f1e5fe53f25b2b919565bbfe2fcf82`.
The last verified Lightsail revision was `201e942f99195eda5197af70d86c6d43c9f8307a`.
Recheck it before any change. This document confers no operational permission.

## What changes

Use the full candidate SHA from the signed-off review record, never a branch name or
a SHA resolved at execution time. The release tar carries the full SHA in its global
PAX comment. Its exact path list is deploy/release-files.txt. Reproduce from a clean
checkout at that SHA with `python3 deploy/release.py package "$RC" "$OUT"` where
OUT is a new absolute path outside the checkout. Compare SHA-256 with the review record.

The static chart now includes main's 83007e6 multi-instrument terminal and 0704c40
advanced chart rendering relative to the server. Its existing browser feeds remain
unchanged. No indicator integration, chart API migration, options analytics or trading
activation is included. The only pages served are the nine reviewed web assets.
The engine and deployment tools stay outside the web root. The candidate uses
19 files unchanged from the implementation source and five adapted files. The
18 excluded paths comprise the trading backend, its UI, its tests and the mixed
runtime suite. Their source and branch history remain on the original Sonu branch.
Exclusion checks use inert test files. The production manifest selects nine web
assets, nine engine files and eleven deployment files. Compared with Phase 1C,
only the engine README and the archive revision should differ.

## Authorization record

The [Delta Exchange India Terms of Use](https://www.delta.exchange/terms-of-use)
were reviewed on 17 December 2026. Under Intellectual Property Rights, restrictions
also apply to API data. Non-personal, public or commercial use requires prior written
consent. The terms also restrict automated extraction, copying and derivative works.
A private host or short test does not establish an exemption.

The official [OHLC history](https://docs.delta.exchange/#get-historical-ohlc-candles)
and [WebSocket documentation](https://docs.delta.exchange/#candlesticks) describe
technical access. History is limited to 2,000 candles per response. The implementation
requests at most 1,500. The 150 connection attempts per IP per five minutes limit is
separate from subscription size. The maximum number of symbols was not independently
established. No applicable storage grant was found. Obtain written authorization or a
binding license that expressly covers all of the following before even a limited trial.

- Delta India BTCUSD, ETHUSD, SOLUSD and XRPUSD perpetuals, automated REST and socket
  access, retries and correcting or backfilling at least 15 days of minute history.
- Minute retention for seven days, derived five-minute retention for fifteen days,
  in-memory higher timeframes and permitted downstream users and applications.
- Server location, private access, limits, attribution, permitted display, restrictions
  on redistribution and backups, derivative rights, expiry and revocation.
- SQLite WAL, free pages, snapshots and deletion obligations. Logical pruning is not
  secure erasure. A stopped service cannot prune. Arrange approved expiry handling
  before intake if physical deletion or a shorter stop window is required.

Record the grant identifier, scope, responsible operator, start, expiry, review date
and stop procedure outside Git. Re-check the current terms. If permission is unclear,
expired or withdrawn, leave the collector off. Do not send requests for permission
or set approvals as part of this procedure. No exchange API keys are needed.

## Release approvals and preflight

1. Follow AGENTS.md. Only the user initiates an update. Verify the local release
   bundle and clean isolated Sonu checkout against the approved SHA and tree.
   This local branch has a different history from GitHub Sonu. Never publish it
   to that ref or merge GitHub Sonu into this candidate. Preserve the reviewed
   bundle as the independent backup. Check the GitHub main and Sonu tips again.
2. Show the exact commit, diff and checksums. Stop on any drift. Require the
   first explicit manual approval before any main update. Only the direct
   fast-forward from the recorded main parent to the reviewed candidate is
   in scope. Never force-push. Independently verify GitHub main, its parent
   and tree, and confirm all other remote refs are unchanged.
3. Obtain a separate second explicit manual approval for the static AWS change.
   Include the known-good previous SHA and automatic restoration if checks fail.
   No collector installation, activation or strategy is covered by that approval.
4. Use the existing instance only. Verify host identity using a trusted known-hosts
   record, UTC sync, free disk and RAM, release lock availability, HTTPS origin,
   GitHub read access, stable chart HTTP and private HTTPS, chart unit hash and
   permission to restart that unit. Record HEAD, DEPLOYED, sparse selection and
   untracked files. The only accepted untracked file is DEPLOYED. The updater will
   refuse a changed chart service, unexpected assets or missing existing checkout.
   It does not provision a fresh server. Keep the chart online during staging.

### Approved static release procedure

Use the clean reviewed checkout. FROM is the verified full deployed commit. RC is
the exact approved commit. The PowerShell wrapper delegates to Bash. When PowerShell
is unavailable the equivalent client entry point is `bash deploy/dispatch.sh apply
"$FROM" "$RC"`. The old unpinned bootstrap is obsolete. The server entry point
requires the checked driver on stdin and cannot be run by itself.

```powershell
./deploy/deploy.ps1 -FromCommit $FROM -ExpectedCommit $RC -Action apply
```

Only a shallow, sparse clone of the exact GitHub main revision is eligible. The
driver validates selected Git blobs, the old active tree and unit, and readiness.
A release lock serializes swaps. The previous checkout is retained under
`~/.cryptoapp-previous/<FROM>`. The two same-filesystem renames are not a single
atomic transaction. During the brief restart the old chart may still be served.
Post-checks compare SHA, marker, file tree, service, HTTP content, module MIME type
and GitHub main. An identical healthy deployment is verified without another restart.
On failure, the updater attempts restoration, restarts the former chart and returns
failure. Stop and investigate any failure. A power outage or failed recovery restart
requires manual recovery from the retained checkout under separate authorization.
Do not remove a retained checkout while a rollback depends on it.

After a successful run independently verify `git rev-parse HEAD`, `cat DEPLOYED`,
the GitHub main SHA, `systemctl is-active cryptoapp-chart`, loopback HTTP 200,
the authorized Tailscale HTTPS URL and the exact manifest. Confirm the collector
is still inactive and no additional services appeared. Verify chart behavior with synthetic
browser intercepts unless live testing is authorized. Preserve a sanitized release log.

### Rollback

For an explicitly approved reversal use the same clean client checkout at RC,
`bash deploy/dispatch.sh rollback "$RC" "$FROM"`. This restores the verified archived
main checkout only. It never moves GitHub refs. Repeat the HTTP, service, SHA, marker,
and HTTPS checks against FROM. If the swap was interrupted and the live directory
is absent, stop automated attempts. Verify the private backup path, HEAD, marker,
unit, clean tree and assets before the operator restores the known-good directory
and restarts only the chart under the approved recovery procedure. Reconcile the
repository separately using a reviewed revert, never a reset of main.

## Optional collector preparation

Keep this separate from chart release. On an approved exact installation, as the
unprivileged deploy account, build in a new private directory outside Git. Use
`bash deploy/prepare-market-data.sh "$RC" "$BUILD"` from the verified sparse checkout.
The temporary venv uses a hash-pinned public websockets 15.0.1 wheel. Check the build
digest independently, inspect CONTENTS, confirm the exact source and wheel, and retain
the reviewed digest. Existing builds are checked before reuse. No live feed is used.

Only after independent installation approval, with the service inactive and
authorization environment absent, use `bash deploy/install-market-data.sh "$RC"
"$BUILD" "$DIGEST"`. Use a trusted administrator and a private build location. Verify
root ownership, the non-login account, the systemd unit, and the target of
`/opt/cryptoapp/market-data/current`. The unit starts neither on installation nor
as part of the chart updater. Check that it remains disabled. The fixed system Python
uses separately vendored dependencies. Systemd owns the 0700 state directory
`/var/lib/cryptoapp-market-data`. Files are private to the collector. The chart
account must have no access. Verify with the actual account before live use.
Keep the candle database exclusive to this service.

For an authorized collector recovery, stop that unit first, verify the approved
prior build, state compatibility and SQLite integrity. Re-select the retained
root-owned version and corresponding reviewed unit under operator control. Reload
unit definitions. Do not swap binaries under a running worker. A chart rollback
has no effect on this pointer. On first-install failure leave collection disabled.
For corruption, preserve the database and sidecars together if the grant permits.
Use a consistent online SQLite backup or coordinated stopped copy only where
permitted. Never delete a WAL or restore a mismatched snapshot. Reconcile gaps from
authorized history only. No rollback grants permission to resume collection.

## Controlled validation after separate written permission and user approval

These are proposed acceptance criteria, not measured live results. Keep trading off.
Use a bounded, supervised, non-boot-enabled trial. Agree on an end time, independent
stop mechanism and operator before starting. At expiry stop the service, remove the
acknowledgement through authorized operations and verify inactivity, then apply the
approved data disposition policy. Never leave an unmonitored approval file.

1. Verify identity, UTC, resource limits, scope and the exact installed revision.
   A root-managed 0600 /etc/cryptoapp-market-data.env can contain only the approved
   symbols and operator acknowledgement. The existing DELTA_COLLECTION_AND_RETENTION_APPROVED
   check requires literal yes. No file or approval value is provided by this release.
2. During the first 30 minutes verify a single writer, one subscription, four
   eligible symbols, recent REST reconciliation and bounded backfill. Expect up to
   10,080 minute and 4,320 five-minute rows per market at full coverage. Do not
   synthesize history for legitimate gaps. Escalate an unexplained unfinished sweep.
3. Compare at least 30 finalized minutes per symbol to authorized exchange responses,
   sampling retention edges, reconnection and current history. Require exact aligned
   timestamps and OHLCV within exchange precision. Independently rebuild 5m, 1h,
   4h, daily and Monday-UTC weekly buckets. Exclude gaps, open bars and unconfirmed
   data. Check primary key uniqueness and SQLite integrity using short-lived readers.
4. In a controlled test instance simulate a socket loss, a missing interval, an
   unclean process exit and a stalled writer. Never damage production rows or change
   host firewall rules. Observe reconnect with 5–60 second backoff, 429 cooldown,
   resubscription, repair by the next successful sweep and absence of duplicates.
   Verify 20-second process restart delay, 120-second watchdog, and four-start limit
   per ten minutes. Configuration errors and storage safety exits require operator
   review. Repeated failure is a stop condition.
5. Check health every 30 seconds as the service user from the selected release with
   its vendor directory on PYTHONPATH. Use `python3 -B -s -m market_data health`.
   Require current heartbeats, no sustained pending/missing bars after recovery,
   zero finalized lag and fresh socket events. Investigate stale heartbeat over
   90 seconds or any unexpected restart. Check service state even when the last
   snapshot is healthy. Stop on integrity errors, unexpected external access,
   persistent resource alarms, chart impact or authorization uncertainty.
6. If explicitly allowed, extend observation to 24 hours. Sample RSS, CPU seconds,
   free space, DB/WAL, checkpoint backlog, journald use, systemd memory and restart
   counts every five minutes. Compare CPU deltas to elapsed time. Investigate
   sustained RSS at 64 MiB, WAL above 2 MiB or a rising checkpoint backlog.
   System limits are 80/128 MiB, 30% of one CPU and 16 tasks. Exit 78 protects
   the 512 MiB free reserve, 32 MiB WAL and 128 MiB SQLite footprint thresholds.
   Journal rate limits do not cap host-wide retention. Verify journal rotation,
   disk quota and free space separately. Confirm rolling cutoffs during the trial.
   Any longer soak or 24/7 operation requires a new explicit decision.
