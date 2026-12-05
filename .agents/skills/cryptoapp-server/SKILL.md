---
name: cryptoapp-server
description: Connect to the CryptoApp Lightsail server as ec2-user over Tailscale. Use for running server commands, checking logs and services, and verifying deployments.
---

# CryptoApp server (Lightsail, SSH)

The default SSH endpoint is `ec2-user@100.94.140.2:22`.

## Codex Cloud

From the repository root, run this in the Cloud outer executor with `LIGHTSAIL_KEY` configured. Use the command tool's escalation flow for access to the Cloud TCP proxy.

```bash
bash deploy/cloud-ssh.sh whoami
```

Expect `ec2-user`. The helper uses HTTP CONNECT through `proxy:8088`. The tailnet policy must allow the Cloud device to reach the server on TCP 22. The helper stores the private key temporarily with restricted permissions and removes it on exit. By default it accepts the host key on first use for that invocation. Set `CRYPTOAPP_KNOWN_HOSTS` to an absolute path containing an independently verified host key to enforce host verification.

Use the same helper for other remote commands, such as `bash deploy/cloud-ssh.sh 'systemctl status cryptoapp-chart --no-pager'`.

## Teammate machines

Connect Tailscale with access to `100.94.140.2:22`, then check access with `ssh cryptoapp "whoami"`. Expect `ec2-user`. If the alias is missing, see Setup below.

Run commands non-interactively with the alias on teammate machines. It works from both PowerShell and Git Bash:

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
- **Access:** SSH uses Tailscale. Check the dashboard's private HTTPS endpoint on this server with `tailscale serve status`.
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
       HostName 100.94.140.2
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
- **Timeout**: check Tailscale enrollment, the TCP 22 grant, and the SSH listener.
- **Host key changed**: verify the new host key with the server owner before updating your known-hosts entry.
- Revoking a person's access: remove their line (it ends with their `-C` comment) from `~/.ssh/authorized_keys` on the server.
