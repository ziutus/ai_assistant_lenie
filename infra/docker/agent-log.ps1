# ============================================================================
# agent-log.ps1 - opakowanie PowerShell na agent-log.sh (dziennik oczekiwan agentow)
#
#   .\agent-log.ps1 blocked -Reason ci -Detail "PR 123"
#   .\agent-log.ps1 resumed -Reason ci
#   .\agent-log.ps1 -Report [-Days 7]
# ============================================================================
[CmdletBinding(PositionalBinding = $false)]
param(
    [Parameter(Position = 0)]
    [string]$Command,
    [string]$Reason,
    [string]$Detail,
    [string]$Task,
    [string]$Branch,
    [string]$Agent,
    [switch]$Report,
    [int]$Days,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PassThrough = @()
)

. "$PSScriptRoot\nas-common.ps1"

$flags = @()
if ($Command) { $flags += $Command }
if ($Reason)  { $flags += "--reason=$Reason" }
if ($Detail)  { $flags += "--detail=$Detail" }
if ($Task)    { $flags += "--task=$Task" }
if ($Branch)  { $flags += "--branch=$Branch" }
if ($Agent)   { $flags += "--agent=$Agent" }
if ($Report)  { $flags += "--report" }
if ($Days)    { $flags += "--days=$Days" }

Invoke-NasBashScript -Script "agent-log.sh" -Arguments ($flags + @($PassThrough))
$exitCode = $LASTEXITCODE
exit $exitCode
