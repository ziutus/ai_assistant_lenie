# ============================================================================
# nas-health.ps1 - Wrapper PowerShell na nas-health.sh
#
# Cala logika jest w nas-health.sh (dziala z Git Bash / WSL). Ten wrapper
# tylko wygodnie odpala go z PowerShell i przekazuje kod wyjscia.
#
#   .\nas-health.ps1                # pelny raport (HTTP + SSH)
#   .\nas-health.ps1 -NoSsh         # tylko sondy sieciowe
#   .\nas-health.ps1 -Logs          # + ostatnie linie logu backendu
#   .\nas-health.ps1 -Json          # + zwiezle podsumowanie JSON
#   .\nas-health.ps1 -Watch 900     # powtarzaj co 900 s
#   .\nas-health.ps1 -Watch 900 -LogFile nas-health.log
#
# LENIE_API_KEY z otoczenia (jesli ustawiony) jest przekazywany dalej.
# ============================================================================
[CmdletBinding()]
param(
    [switch]$NoSsh,
    [switch]$Logs,
    [switch]$Json,
    [int]$Watch,
    [string]$LogFile
)

. "$PSScriptRoot\nas-common.ps1"

$fwd = @()
if ($NoSsh) { $fwd += "--no-ssh" }
if ($Logs)  { $fwd += "--logs" }
if ($Json)  { $fwd += "--json" }
if ($Watch) { $fwd += "--watch=$Watch" }
if ($LogFile) { $fwd += "--log-file=$($LogFile -replace '\\','/')" }

Invoke-NasBashScript -Script "nas-health.sh" -Arguments $fwd
exit $LASTEXITCODE
