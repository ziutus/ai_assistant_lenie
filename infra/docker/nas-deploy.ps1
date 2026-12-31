# ============================================================================
# nas-deploy.ps1 - opakowanie PowerShell na nas-deploy.sh
#
# Cala logika (preflight NAS, blokada rownoleglych wdrozen, rejestr agentow,
# --reason, budowanie, push do rejestru, migracje, compose up) jest w
# nas-deploy.sh. Ten skrypt tylko znajduje Git Bash, zamienia parametry na flagi
# i oddaje kod wyjscia - ma wiec zawsze te same funkcje co wersja bash
# (zasada w AGENTS.md; wspolne funkcje: nas-common.ps1).
#
#   .\nas-deploy.ps1 -Service backend -Reason "po co to wdrozenie"
#   .\nas-deploy.ps1 -Service frontend,app2 -Reason "..."
#   .\nas-deploy.ps1 -ListDeploys                 # rejestr agentow na NAS
#   .\nas-deploy.ps1 -Slot auto -Reason "..."         # ten branch w slocie testowym; -Release zwalnia
#   .\nas-deploy.ps1 -MarkDone                    # wpis wlasnego brancha: przetestowane
#   .\nas-deploy.ps1 -MarkDone -MarkDoneName NAZWA
#   .\nas-deploy.ps1 -Service backend -SkipBuild | -CloudBuild | -LocalBuild | -ComposeOnly | -SyncCompose
#   .\nas-deploy.ps1 -PreflightOnly | -SkipPreflight | -ForceUnlock | -AckOverwrite | -NoImplied
#   .\nas-deploy.ps1 --dowolna-flaga-z-nas-deploy.sh   # nieznane argumenty ida dalej bez zmian
# ============================================================================
[CmdletBinding()]
param(
    # Nazwy uslug jak w nas-deploy.sh (frontend, backend, worker, ..., all); brak = domyslne uslugi.
    [string[]]$Service = @(),
    [string]$Reason,
    [switch]$SkipBuild,
    [switch]$FromGhcr,
    [switch]$LocalBuild,
    [switch]$CloudBuild,
    [switch]$ComposeOnly,
    [switch]$SyncCompose,
    [switch]$PreflightOnly,
    [switch]$SkipPreflight,
    [switch]$ForceUnlock,
    [switch]$AckOverwrite,
    [switch]$NoImplied,
    [switch]$ListDeploys,
    [switch]$MarkDone,
    [string]$MarkDoneName,
    [ValidateSet("1", "2", "3", "4", "auto")][string]$Slot,
    [switch]$Release,
    [switch]$OwnDb,
    [switch]$RefreshDb,
    [string[]]$Worker = @(),
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PassThrough = @()
)

. "$PSScriptRoot\nas-common.ps1"

$flags = @()
if ($SkipBuild)     { $flags += "--skip-build" }
if ($FromGhcr)      { $flags += "--from-ghcr" }
if ($LocalBuild)    { $flags += "--local-build" }
if ($CloudBuild)    { $flags += "--cloud-build" }
if ($ComposeOnly)   { $flags += "--compose-only" }
if ($SyncCompose)   { $flags += "--sync-compose" }
if ($PreflightOnly) { $flags += "--preflight-only" }
if ($SkipPreflight) { $flags += "--skip-preflight" }
if ($ForceUnlock)   { $flags += "--force-unlock" }
if ($AckOverwrite)  { $flags += "--ack-overwrite" }
if ($NoImplied)     { $flags += "--no-implied" }
if ($ListDeploys)   { $flags += "--list-deploys" }
if ($Slot)          { $flags += "--slot=$Slot" }
if ($Release)       { $flags += "--release" }
if ($OwnDb)       { $flags += "--own-db" }
if ($RefreshDb)   { $flags += "--refresh-db" }
if ($Worker)      { $flags += "--worker=$($Worker -join ',')" }
if ($Reason)        { $flags += "--reason=$Reason" }
if ($MarkDone)      { $flags += $(if ($MarkDoneName) { "--mark-done=$MarkDoneName" } else { "--mark-done" }) }

Invoke-NasBashScript -Script "nas-deploy.sh" -Arguments ($flags + @($Service) + @($PassThrough))
$exitCode = $LASTEXITCODE
exit $exitCode
