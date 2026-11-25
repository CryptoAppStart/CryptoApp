---
name: cryptoapp-server
description: Run commands on, copy files to, or deploy to the CryptoApp server, an AWS Lightsail instance in Sydney (ap-southeast-2) running Amazon Linux 2023, over SSH with `ssh cryptoapp`. Use whenever a task needs the remote server, such as running or scheduling a data pull there, deploying code, checking logs, services, disk or memory, installing packages, or when the user mentions the server, Lightsail, EC2, the VM, the box or "remote".
---

# CryptoApp server (Lightsail, SSH)

| | |
|---|---|
| Instance | Lightsail `CryptoApp`, region ap-southeast-2 (Sydney), account 263346500898 |
| OS | Amazon Linux 2023: `dnf` package manager, 2 vCPU, ~1 GB RAM, 40 GB disk |
| Address | `3.107.177.198` (public IPv4; can change, see Troubleshooting) |
| User | `ec2-user`, with passwordless `sudo` |
| SSH alias | `cryptoapp` (defined in each person's `~/.ssh/config`, see Setup) |

As of 2026-11-25 the server has `python3` 3.9 and `rsync`. It has no `git`, `pip3`, `docker`, `node`, `uv` or `tmux`; install them with `sudo dnf install -y <pkg>` when a task needs them.

## Using it

**First, check access with `ssh cryptoapp "whoami"`.** If it prints `ec2-user`, this machine is already set up, whatever the key file is called, so skip Setup. If it fails, see Troubleshooting. Don't generate new keys or edit `authorized_keys` without asking the user.

Always run commands non-interactively with the alias. It works from both PowerShell and Git Bash:

```powershell
ssh cryptoapp "uptime; df -h /; free -h"           # run a command
ssh cryptoapp "sudo dnf install -y git python3-pip" # install packages
scp ./script.py cryptoapp:~/app/                    # copy a file up
scp cryptoapp:~/app/data/out.csv ./data/            # copy a file down
```

From Git Bash, `rsync -az --delete ./src/ cryptoapp:~/app/src/` syncs a folder. Pass `-e "ssh"` if it can't find the alias.

For anything long-running, don't hold an SSH session open. Either start it with `nohup ... > ~/logs/x.log 2>&1 &`, or, better, run it as a systemd service or timer so it survives reboots:

```bash
# on the server, via: ssh cryptoapp "sudo tee /etc/systemd/system/<name>.service" < local.service
sudo systemctl daemon-reload && sudo systemctl enable --now <name>
journalctl -u <name> -n 100 --no-pager   # logs
```

Quote the remote command in double quotes from PowerShell. For multi-line remote scripts, write them to a local file and pipe them in: `Get-Content x.sh | ssh cryptoapp "bash -s"` (PowerShell) or `ssh cryptoapp 'bash -s' < x.sh` (Bash).

## Deployed app: live BTC chart

- **What it is:** `web/`, a static page (TradingView Lightweight Charts) that pulls data in the browser from Delta's public REST and WebSocket APIs.
- **On the server:** `~/cryptoapp` is a **git checkout of `main`**. It's shallow (latest commit only), partial (`--filter=blob:none`) and sparse (only `web/` and `deploy/`), so it never downloads the full repo or its history. It pulls with a **read-only GitHub deploy key** (`~/.ssh/github_deploy_cryptoapp`). `~/cryptoapp/DEPLOYED` records the live commit. Systemd unit `cryptoapp-chart` (`python3 -m http.server`, bound to `127.0.0.1:8050`) serves `web/` and restarts on crash and reboot.
- **Access:** private, through Tailscale only, with no public port. The server is node `cryptoapp` (`100.96.242.62`) in the CryptoApp tailnet (`tailf6ef97.ts.net`). `tailscale serve` publishes it as `https://cryptoapp.tailf6ef97.ts.net`. Viewers must be in that tailnet, or have the node shared with them, and have Tailscale running.
- **Deploy:** **only what is on GitHub `main` goes live.** Merge or push the change to `main` first, then run `./deploy/deploy.ps1` (or `ssh cryptoapp "bash ~/cryptoapp/deploy/server-update.sh"`). The server fetches the newest `main` commit, hard-resets to it, reinstalls the unit if it changed, and restarts. Never edit files on the server: the next deploy discards them. To see what's live, run `ssh cryptoapp "cat ~/cryptoapp/DEPLOYED"`.
- **Check:** `ssh cryptoapp "systemctl status cryptoapp-chart --no-pager; tailscale serve status"`, and logs with `journalctl -u cryptoapp-chart -n 50 --no-pager`.

## Rules
- **Ask the user before anything destructive or outward-facing**: deleting data, `rm -rf`, stopping or disabling services, rebooting, opening firewall ports, changing SSH config or `authorized_keys`. Reading state, installing packages and copying new files is fine for the task at hand.
- Never commit or print private keys. Never copy keys onto the server, other than appending a public key to `authorized_keys` when the user asks.
- With only ~1 GB of RAM, avoid heavy builds on the server. Build locally and copy the artifacts up.

## Setup from an access folder (the usual case for a teammate)

If the user gives a folder path holding `cryptoapp_<name>`, `cryptoapp_<name>.pub`, `config` and `setup.ps1`/`setup.sh`, run its setup script. Both scripts are safe to re-run: they copy the key into `~/.ssh`, lock its permissions, add `Host cryptoapp` only if it isn't already there, then test with `whoami`.

```powershell
powershell -ExecutionPolicy Bypass -File "<folder>\setup.ps1"   # Windows
```
```bash
bash "<folder>/setup.sh"                                         # Mac/Linux
```

It should end with `OK: connected as ec2-user`. If `~/.ssh/config` already has a different `Host cryptoapp` entry, the script leaves it alone; show it to the user before changing anything. Afterwards, suggest the user delete the folder, because the key now lives in `~/.ssh`. Never copy the private key into the repo.

## Setup without an access folder (once per machine or person)

1. Create a personal key with no passphrase (Git Bash; PowerShell mangles an empty `-N`):
   ```bash
   ssh-keygen -q -t ed25519 -f ~/.ssh/cryptoapp_agent -N "" -C "<name>@cryptoapp"
   ```
   On Windows, restrict it: `icacls $HOME\.ssh\cryptoapp_agent /inheritance:r /grant:r "$($env:USERNAME):(R)"`.
2. Get the public key onto the server. Someone who already has access runs:
   `ssh cryptoapp "echo '<contents of cryptoapp_agent.pub>' >> ~/.ssh/authorized_keys"`.
   Otherwise, use Lightsail console → instance → Connect using SSH (browser terminal) and append it there.
3. Add this to `~/.ssh/config`:
   ```
   Host cryptoapp
       HostName 3.107.177.198
       User ec2-user
       IdentityFile ~/.ssh/cryptoapp_agent
       IdentitiesOnly yes
       BatchMode yes
       StrictHostKeyChecking accept-new
       ConnectTimeout 10
       ServerAliveInterval 30
   ```
4. Verify it with `ssh cryptoapp "whoami"`, which should print `ec2-user`.

## Troubleshooting
- **`Could not resolve hostname cryptoapp`**: the `~/.ssh/config` entry is missing on this machine. Do Setup.
- **`Permission denied (publickey)`**: this machine's key isn't in the server's `authorized_keys`. Do Setup step 2.
- **Timeout**: either the instance is stopped, or its IP changed (the public IP changes on stop and start unless a Lightsail static IP is attached), or the Lightsail firewall (Networking tab) doesn't allow TCP 22 from your IP. Check the console, then update `HostName`.
- **`REMOTE HOST IDENTIFICATION HAS CHANGED`**: expected after the instance is rebuilt or the IP is reassigned. Confirm with the user, then `ssh-keygen -R 3.107.177.198`.
- Revoking a person's access: remove their line (it ends with their `-C` comment) from `~/.ssh/authorized_keys` on the server.
