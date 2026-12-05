# New laptop setup (for the coding agent to follow)

**Agent:** work through these steps in order on the user's laptop. Mark each `[x]` in your reply as you finish it.
- Run every check first, and skip anything already done.
- **Stop and hand over to the user** at each **👤 USER** step: sign-ins, approvals, sending files. Never type passwords or codes yourself.
- Ask before installing software; one "yes" covers the whole install list in step 1.
- At the end, report the results of step 7 exactly as they came out.

Commands are for **Windows (PowerShell 7)**. The Mac equivalents are in brackets.

---

## 0. Who is this for?
Ask the user:
1. **Their name**, which is their branch: `Kapil`, `Shubham` or `Sonu`.
2. **The path to their access folder.** It's a folder they were sent containing `cryptoapp_<name>`, `cryptoapp_<name>.pub`, `config`, `setup.ps1` and `setup.sh`. If they don't have one, use step 5b instead of 5a.

## 1. Install the tools (check first, install only what's missing)

| Check | If missing (Windows) | Mac |
|---|---|---|
| `git --version` | `winget install --id Git.Git -e` (includes **Git Bash**, which the Claude guard hook and `ssh-keygen` need) | `brew install git` |
| `gh --version` | `winget install --id GitHub.cli -e` | `brew install gh` |
| `python --version` (3.x) | `winget install --id Python.Python.3.13 -e` | `brew install python` |
| `ssh -V` | Windows OpenSSH (built in). Otherwise Settings → Optional features → OpenSSH Client | built in |
| `tailscale version` | `winget install --id Tailscale.Tailscale -e` | `brew install --cask tailscale` |
| `uv --version` (optional, for `charts/` scripts) | `irm https://astral.sh/uv/install.ps1 \| iex` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |

After installing, open a **new** terminal so PATH updates take effect. If a command still isn't found, use its full path, for example `C:\Program Files\GitHub CLI\gh.exe`.

## 2. GitHub access
- 👤 **USER:** they must already be a **collaborator** on `YadavKapil/CryptoApp` (the repo owner adds them under Settings → Collaborators). If `gh repo view YadavKapil/CryptoApp` fails with "not found", stop here and tell them.
- 👤 **USER:** run `gh auth login` in a terminal: choose GitHub.com, then HTTPS, then log in with a web browser. Then run `gh auth setup-git`.
- Check: `gh auth status` shows them logged in, and `gh repo view YadavKapil/CryptoApp --json name` works.

## 3. Clone the repo and switch to their branch
Put it **outside OneDrive or Dropbox**, because synced folders can corrupt `.git`:
```powershell
New-Item -ItemType Directory -Force "$HOME\Git" | Out-Null
git clone https://github.com/YadavKapil/CryptoApp.git "$HOME\Git\CryptoApp"
cd "$HOME\Git\CryptoApp"
git switch <Name>            # Kapil, Shubham or Sonu; never work on main
git config user.name  "<Name>"
git config user.email "<their GitHub email>"
```
Check: `git branch --show-current` prints their name. Then read `AGENTS.md`; its rules apply from here on.

## 4. Fix the clock
Exchange timestamps and TLS need an accurate clock (one dev PC was 37 s fast).
- Windows: `w32tm /resync` (may need an admin shell). Otherwise 👤 **USER:** Settings → Time & language → Date & time → **Sync now**.
- Mac: System Settings → General → Date & Time → *Set automatically*.

## 5. Server access (required)

Connect Tailscale as described in step 6 before testing SSH. In Codex Cloud, use the proxy workflow in the [server skill](.agents/skills/cryptoapp-server/SKILL.md).

### 5a. With an access folder (the usual case)
```powershell
powershell -ExecutionPolicy Bypass -File "<access folder>\setup.ps1"     # Mac: bash "<access folder>/setup.sh"
```
It copies the key into `~/.ssh`, locks its permissions, adds a `Host cryptoapp` entry (only if missing) and tests the login. It must end with **`OK: connected as ec2-user`**.
- If `~/.ssh/config` already has a *different* `Host cryptoapp` entry, the script leaves it alone. Show the entry to the user before changing anything.
- Afterwards, 👤 **USER:** delete the access folder (or move it somewhere safe). The key now lives in `~/.ssh`. Never copy the key into the repo.

### 5b. Without an access folder
1. Create a personal key with **Git Bash** on Windows, because PowerShell mangles the empty passphrase:
   ```bash
   ssh-keygen -q -t ed25519 -f ~/.ssh/cryptoapp_<name> -N "" -C "<name>@cryptoapp"
   ```
   On Windows, then lock it down: `icacls "$HOME\.ssh\cryptoapp_<name>" /inheritance:r /grant:r "$($env:USERNAME):(R)"`.
2. 👤 **USER:** send the **public** key (`~/.ssh/cryptoapp_<name>.pub`, one line starting `ssh-ed25519`) to someone who already has server access, and ask them to add it to the server. Their agent appends it to `~/.ssh/authorized_keys` on the server (see the `cryptoapp-server` skill). **Never send the private key.**
3. Add this to `~/.ssh/config`:
   ```
   Host cryptoapp
       HostName 100.94.140.2
       User ec2-user
       IdentityFile ~/.ssh/cryptoapp_<name>
       IdentitiesOnly yes
       BatchMode yes
       StrictHostKeyChecking accept-new
       ConnectTimeout 10
       ServerAliveInterval 30
   ```
4. Once the user confirms the key was added: `ssh cryptoapp "whoami"` must print `ec2-user`.

## 6. Tailscale (to see the live dashboard)
- 👤 **USER:** accept the invite to the CryptoApp tailnet (the owner sends it from admin → Users → Invite users). Then sign in to the Tailscale app with the **invited email**. If they're already in another tailnet, they use *Accounts → Add account* and switch to this one.
- Check: `tailscale status` lists `cryptoapp` (100.94.140.2), and `tailscale ping -c 1 cryptoapp` gets a pong.

## 6b. Agent setup (Codex is the team default)
- **Codex:** nothing to install for the skills. Start Codex **inside the repo folder**: it reads `AGENTS.md` and loads the team skills from `.agents/skills/` automatically. Check: in Codex, type `$` or `/skills`. It should list `delta-exchange-data`, `cryptoapp-server` and `go-live`.
- Codex runs commands in a sandbox that may block network access (`ssh cryptoapp`, `git push`, `curl`). Approve those commands when Codex asks, or allow network access for this project in Codex's settings.
- **Claude Code (optional):** link the skills once (the link is gitignored). Windows: `New-Item -ItemType Junction -Path .claude\skills -Target .agents\skills`. Mac/Linux: `ln -s ../.agents/skills .claude/skills`.

## 7. Verify everything (report each line)
```powershell
git branch --show-current                                   # → <Name>, not main
git status -sb                                              # → in sync with origin/<Name>
ssh cryptoapp "whoami"                                      # → ec2-user
(Invoke-WebRequest https://cryptoapp.tailf6ef97.ts.net/).StatusCode   # → 200 (Mac: curl -s -o /dev/null -w "%{http_code}" <url>)
```
- **Local dashboard:** start `python -m http.server 8060 --directory web` (in the background or another terminal), open **http://127.0.0.1:8060**, and confirm the price updates within a few seconds. Then stop the server.
- **Live dashboard:** **https://cryptoapp.tailf6ef97.ts.net** (needs Tailscale connected).
- **Codex:** in a new Codex session in the repo, `/skills` lists the three team skills.
- **Claude Code only:** the guard hook loads in sessions *started* in the repo. Tell the user to open a **new** Claude Code session in the repo folder before doing any real work.

## Done: tell the user
- Their branch, the repo location, and the two dashboard links (local and live).
- How they'll work:
  1. Make changes on their branch and preview them locally.
  2. Commit and push the branch.
  3. When they decide, they ask the agent to "go live". **Don't offer to go live yourself** (see `AGENTS.md`).

## Not needed
- **API keys or exchange accounts:** all data comes from Delta's public API.
- **AWS CLI or an AWS login:** only needed for Lightsail console tasks.
- **Node or npm:** there's no build step.
