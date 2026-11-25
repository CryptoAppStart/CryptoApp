#!/usr/bin/env bash
# Claude Code PreToolUse guard for the CryptoApp branch conventions (a soft guard: it shapes what agents do,
# but doesn't stop a human using git directly).
#   - Work happens on personal branches. Committing, or a non-fast-forward merge, while on main is blocked.
#   - Going live needs two manual approvals from the user (forced permission prompts, whatever the agent says):
#       approval 1: any `git push` that updates main
#       approval 2: running the deploy (deploy.ps1 / server-update.sh)
#   - Force pushes and history rewrites on main are blocked.
# Input: the PreToolUse JSON on stdin (Bash or PowerShell tool). Uses only bash, grep and sed (no jq),
# so it runs in Git Bash on Windows and on macOS/Linux.
input=$(cat)

# Pull the tool's command string out of the JSON. The patterns below are tolerant of JSON escaping.
cmd=$(printf '%s' "$input" | sed -n 's/.*"command"[[:space:]]*:[[:space:]]*"\(.*\)".*/\1/p' | head -c 20000)
[ -z "$cmd" ] && exit 0

branch=$(git -C "${CLAUDE_PROJECT_DIR:-.}" branch --show-current 2>/dev/null)
# A command that switches to main first (e.g. `git switch main; git commit ...`) counts as being on main.
if printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+(switch|checkout)[[:space:]]+main([^[:alnum:]_-]|$)'; then onmain=1
elif [ "$branch" = "main" ]; then onmain=1; else onmain=0; fi

emit() { # $1 = deny|ask, $2 = reason shown to the user and the agent
  local reason=${2//\"/\'}
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"%s","permissionDecisionReason":"%s"}}\n' "$1" "$reason"
  exit 0
}

# 1) Force pushes and history rewrites: never.
if printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+push([^;&|]*)([[:space:]](--force|-f|--force-with-lease)([[:space:]=]|$)|[[:space:]]\+[[:alnum:]])'; then
  emit deny "CryptoApp convention: force-push is not allowed. Re-sync your branch with 'git merge origin/main' instead."
fi
if [ "$onmain" = 1 ] && printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+(reset[[:space:]]+--hard|rebase|commit[[:space:]][^;&|]*--amend)'; then
  emit deny "CryptoApp convention: don't rewrite history on main. Use 'git revert' (see the go-live skill's 'Rolling back' section)."
fi

# 2) No direct work on main.
if [ "$onmain" = 1 ] && printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+commit([[:space:]]|$)' \
   && ! printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+revert'; then
  emit deny "CryptoApp convention: never commit on main. Switch to your own branch (git switch <YourName>), commit there, then use the go-live skill."
fi
if [ "$onmain" = 1 ] && printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+(merge|pull)([[:space:]]|$)' \
   && ! printf '%s' "$cmd" | grep -Eq -- '--ff-only'; then
  emit deny "CryptoApp convention: on main, only fast-forward merges are allowed (git merge --ff-only <branch>, git pull --ff-only). Resolve conflicts on your own branch first."
fi

# 3) Going live: two forced manual approvals.
if printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+push'; then
  if printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+push[^;&|]*[[:space:]:]main([^[:alnum:]_-]|$)' \
     || { [ "$onmain" = 1 ] && printf '%s' "$cmd" | grep -Eq 'git[[:space:]]+push([[:space:]]+origin)?[[:space:]]*($|[;&|"])'; }; then
    emit ask "GO-LIVE APPROVAL 1 of 2: this pushes to GitHub main (shared code). Approve only if you reviewed what is going live."
  fi
fi
if printf '%s' "$cmd" | grep -Eq 'deploy\.ps1|server-update\.sh'; then
  emit ask "GO-LIVE APPROVAL 2 of 2: this deploys GitHub main to the live server (https://cryptoapp.tailf6ef97.ts.net). Approve to go live."
fi

exit 0
