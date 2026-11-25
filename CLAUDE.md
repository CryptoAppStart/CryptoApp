@AGENTS.md

## Claude Code specifics
- `.claude/settings.json` runs `.claude/hooks/guard-main.sh` before every shell command. It blocks commits and non-fast-forward merges on `main` and force-pushes, and it forces a manual permission prompt for **approval 1** (pushing `main`) and **approval 2** (deploying). Don't work around it. If it blocks something, follow its message.
- To go live, use the `go-live` skill.
- Skills live in `.agents/skills/` (shared with Codex). Claude Code reads `.claude/skills/`, so each Claude user links it once. The link is gitignored and never committed:
  - Windows: `New-Item -ItemType Junction -Path .claude\skills -Target .agents\skills`
  - Mac/Linux: `ln -s ../.agents/skills .claude/skills`
