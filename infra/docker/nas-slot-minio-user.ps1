# Thin wrapper over nas-slot-minio-user.sh - all logic lives there (see AGENTS.md).
param(
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$PassThrough
)
. (Join-Path $PSScriptRoot "nas-common.ps1")

Invoke-NasBashScript -Script "nas-slot-minio-user.sh" -Arguments @($PassThrough)
exit $LASTEXITCODE
