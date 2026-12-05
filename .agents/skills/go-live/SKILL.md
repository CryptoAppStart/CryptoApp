---
name: go-live
description: Take the changes on a personal branch (Kapil, Shubham, Sonu, ...) live on the CryptoApp server. It merges the branch into main, pushes main to GitHub and runs ./deploy/deploy.ps1, then verifies the live dashboard. Use ONLY when the user themselves asks to go live ("go live", "deploy my branch", "ship my changes", "make it live", "push to the server"). Never suggest, offer or prompt going live yourself.
---

> **User-initiated only.** Run this skill only when the user explicitly asks. After finishing any other change, never ask "go live?" or offer it as a next step. Just report that the change is committed on the branch.

# Go live: branch → main → server

The server deploys **only GitHub `main`** (see the `cryptoapp-server` skill). So going live always means: get the branch onto `main`, push `main`, then deploy. Run the steps in order and **stop at the first problem**; never force anything.

**Two manual approvals are required every time** (team convention; see `AGENTS.md`):
- **Approval 1** is the push to `main` (step 4).
- **Approval 2** is the deploy (step 5).

In Claude Code, `.claude/hooks/guard-main.sh` turns both into permission prompts that the user must approve by hand. In other agents (Codex and others), stop and ask the user explicitly at each one. Never treat an earlier "yes" as approval.

## 1. Check the starting point

```powershell
git branch --show-current          # the user's branch, e.g. Kapil (never start on main itself)
git status -s                      # must be empty
```
- If you're on `main`, ask which branch to ship.
- If there are uncommitted changes, show them and ask whether to commit them (on the branch) or leave them out. Never discard them.

## 2. Bring the branch up to date with main, on the branch

```powershell
git fetch origin
git merge origin/main              # conflicts get resolved here, on the branch, not on main
```
- **Conflicts:** stop, show the conflicting files and resolve them with the user. Don't guess.
- If `web/` changed, quickly check the merged result locally: run `python -m http.server 8060 --directory web`, open http://127.0.0.1:8060, and confirm there are no console errors, the price is live and the chart loads.
- Push the branch so it's backed up: `git push`.

## 3. Show what's going live, then confirm

```powershell
git log --oneline origin/main..HEAD     # the commits that will go live
git diff --stat origin/main..HEAD       # the files they touch
```
Show this to the user, so that the approval prompt in step 4 is an informed decision.

## 4. Merge into main and push (approval 1 of 2)

```powershell
$b = git branch --show-current
git switch main
git pull --ff-only origin main
git merge --ff-only $b                  # fast-forward only: step 2 made this possible
git push origin main                    # ← APPROVAL 1: the user approves this push by hand
```
- Run `git push origin main` as its **own** command, so the approval prompt is clearly about the push.
- If `--ff-only` fails, someone pushed to `main` in the meantime. Run `git switch $b` and repeat from step 2. Don't create a merge commit on `main`, and never force-push.

## 5. Deploy and verify (approval 2 of 2)

```powershell
./deploy/deploy.ps1                     # ← APPROVAL 2: the user approves the deploy by hand
```
In Codex Cloud, use the [server skill](../cryptoapp-server/SKILL.md) and run `pwsh -File deploy/deploy.ps1` in the outer executor with `LIGHTSAIL_KEY` configured. The deploy script uses the Cloud SSH helper in that environment. If PowerShell is unavailable, fetch the pushed `main` and stream its deploy script over the same route:

```bash
git fetch origin main &&
  bash deploy/cloud-ssh.sh 'command -v git >/dev/null || sudo dnf install -y -q git; command -v git >/dev/null && bash -s' \
    < <(git show origin/main:deploy/server-update.sh)
```

On a fresh instance, GitHub SSH access with a read-only deploy key must be configured on the server before deployment. Configure Tailscale Serve for the dashboard separately if it has no endpoint.


- If the user declines approval 2, `main` is pushed but not live. Say so, and stop. They can deploy later with `./deploy/deploy.ps1`.
Expect all of these in the output:
- `Deployed main: <old> -> <new>`, where `<new>` equals `git rev-parse --short origin/main`;
- `service: active`;
- `local HTTP 200`;
- the HTTPS endpoint reported by Tailscale Serve, if configured.

Use the same SSH route to check `tailscale serve status` and verify HTTP 200 at the HTTPS endpoint it reports. If Serve is unconfigured, report that dashboard access is pending. If service verification fails, read `journalctl -u cryptoapp-chart -n 50 --no-pager` on the server and stop.

## 6. Finish

```powershell
git switch $b                           # back to the user's branch, ready for the next change
```
Report:
- the commits that went live and the live commit (read `~/cryptoapp/DEPLOYED` using the deployment SSH route);
- the verified dashboard URL, if configured;
- that the user should hard-refresh (Ctrl+F5) to see the change.

## Rolling back

If a release is broken, don't fix it on the server. Revert it on `main` and redeploy:
```powershell
git switch main; git pull --ff-only
git revert --no-edit <bad-commit>       # one revert per bad commit, newest first
git push origin main
./deploy/deploy.ps1
```
Ask the user before reverting. Afterwards, merge `main` back into the personal branch (`git merge origin/main`) so the branch picks up the revert.
