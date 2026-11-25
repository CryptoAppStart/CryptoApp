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

## Rules
- **Ask the user before anything destructive or outward-facing**: deleting data, `rm -rf`, stopping or disabling services, rebooting, opening firewall ports, changing SSH config or `authorized_keys`. Reading state, installing packages and copying new files is fine for the task at hand.
- Never commit or print private keys. Never copy keys onto the server, other than appending a public key to `authorized_keys` when the user asks.
- With only ~1 GB of RAM, avoid heavy builds on the server. Build locally and copy the artifacts up.

## Setup (once per machine or person)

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

## Teammate access (everyone logs in as `ec2-user`)

Chosen setup: each person has their **own key** but logs in as the shared `ec2-user`, which has full sudo. Teammates don't need AWS access. Only the AWS account owner can stop, delete or snapshot the instance or change its firewall.

Keys currently authorized, by their `-C` comment in `~/.ssh/authorized_keys`: `LightsailDefaultKeyPair`, `claude-agent@cryptoapp`, `shubham@cryptoapp`, `sonu@cryptoapp`.

- **Add a person**: on the owner's machine, generate `ssh-keygen -q -t ed25519 -f <dir>/cryptoapp_<name> -N "" -C "<name>@cryptoapp"` outside the repo. Back up `authorized_keys`, then append the `.pub` to it. Test with `ssh -F /dev/null -i <key> ec2-user@<ip> whoami`. Give them the private key, a `Host cryptoapp` config (User `ec2-user`, `IdentityFile ~/.ssh/cryptoapp_<name>`) and the install steps through a private channel.
- **Remove a person**: confirm with the owner first, then run `ssh cryptoapp "cp ~/.ssh/authorized_keys ~/.ssh/authorized_keys.bak && sed -i '/ <name>@cryptoapp$/d' ~/.ssh/authorized_keys"`. Never remove `claude-agent@cryptoapp` or `LightsailDefaultKeyPair` unless the owner explicitly asks.

## Troubleshooting
- **`Could not resolve hostname cryptoapp`**: the `~/.ssh/config` entry is missing on this machine. Do Setup.
- **`Permission denied (publickey)`**: this machine's key isn't in the server's `authorized_keys`. Do Setup step 2.
- **Timeout**: either the instance is stopped, or its IP changed (the public IP changes on stop and start unless a Lightsail static IP is attached), or the Lightsail firewall (Networking tab) doesn't allow TCP 22 from your IP. Check the console, then update `HostName`.
- **`REMOTE HOST IDENTIFICATION HAS CHANGED`**: expected after the instance is rebuilt or the IP is reassigned. Confirm with the user, then `ssh-keygen -R 3.107.177.198`.
- Revoking a person's access: remove their line (it ends with their `-C` comment) from `~/.ssh/authorized_keys` on the server.
