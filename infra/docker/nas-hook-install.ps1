# Thin wrapper over nas-hook-install.sh - all logic lives there (see AGENTS.md).
param(
    [switch]$Status,
    [switch]$Remove,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$PassThrough
)
. (Join-Path $PSScriptRoot "nas-common.ps1")

$flags = @()
if ($Status) { $flags += "--status" }
if ($Remove) { $flags += "--remove" }

Invoke-NasBashScript -Script "nas-hook-install.sh" -Arguments ($flags + @($PassThrough))
exit $LASTEXITCODE
