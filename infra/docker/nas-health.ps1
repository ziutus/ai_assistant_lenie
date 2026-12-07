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
#
# LENIE_API_KEY z otoczenia (jesli ustawiony) jest przekazywany dalej.
# ============================================================================
[CmdletBinding()]
param(
    [switch]$NoSsh,
    [switch]$Logs,
    [switch]$Json
)

. "$PSScriptRoot\nas-common.ps1"

$fwd = @()
if ($NoSsh) { $fwd += "--no-ssh" }
if ($Logs)  { $fwd += "--logs" }
if ($Json)  { $fwd += "--json" }

exit (Invoke-NasBashScript -Script "nas-health.sh" -Arguments $fwd)
