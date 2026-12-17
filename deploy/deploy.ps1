# Requires the two approvals in AGENTS.md. Never resolves a moving tip for the operator.
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{40}$')][string]$FromCommit,
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{40}$')][string]$ExpectedCommit,
    [ValidateSet('apply','rollback')][string]$Action = 'apply'
)
$ErrorActionPreference = 'Stop'
& bash (Join-Path $PSScriptRoot 'dispatch.sh') $Action $FromCommit $ExpectedCommit
exit $LASTEXITCODE
