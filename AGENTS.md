# CryptoApp: rules for every coding agent (Claude Code, Codex, Cursor, ...)

These are team conventions. Follow them exactly.

## Branches
- Each person works **only on their own branch**: `Kapil`, `Shubham` or `Sonu`. **Never commit on `main`, and never work there directly.**
- Before starting, check the branch with `git branch --show-current`. If it's `main`, stop and ask the user which personal branch to switch to.
- Keep the branch fresh with `git merge origin/main`, run **on the personal branch**. Resolve conflicts there.
- **Never force-push, rebase or reset `main`.** To undo something on `main`, use `git revert`.

## Going live (the only way changes reach the server)
**Only the user starts a go-live.** Never suggest, offer or ask about going live yourself: no "Shall I take this live?" or "Ready to deploy?" questions, no go-live buttons or options, and no adding it as a next step. When a change is done, report that it's committed on the branch and stop. Start going live only when the user explicitly asks in their own words (for example "go live", "deploy it", "make it live").

The server deploys **only GitHub `main`**. To go live, follow the procedure in
[`.claude/skills/go-live/SKILL.md`](.claude/skills/go-live/SKILL.md) step by step:
sync the branch → show what will ship → fast-forward `main` → push `main` → `./deploy/deploy.ps1` → verify.

**Two explicit, manual user approvals are required. Never skip or combine them:**
1. **Before pushing to `main`**, stop, show the commits and files going live, and wait for the user to say yes.
2. **Before running the deploy** (`./deploy/deploy.ps1` or `deploy/server-update.sh`), stop again and wait for a second yes.

An earlier "go ahead", or approval for a different change, doesn't count. Ask fresh both times.

## New laptop
Follow [`SETUP.md`](SETUP.md) step by step: tools, GitHub, clone, server SSH, Tailscale, then checks.

## Working locally
- The dashboard is static (`web/`). Preview it with `python -m http.server 8060 --directory web` and open http://127.0.0.1:8060. Nothing local reaches the server.
- Data comes only from Delta Exchange's **public** API. Never add API keys or logins. See `.claude/skills/delta-exchange-data/SKILL.md`.
- Server access and details: `.claude/skills/cryptoapp-server/SKILL.md`. Never edit files on the server directly.
- Never commit secrets, keys or `.env` files.
