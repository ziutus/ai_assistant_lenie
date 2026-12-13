# ============================================================================
# nas-common.ps1 - wspolne funkcje skryptow PowerShell (dot-source: . "$PSScriptRoot\nas-common.ps1")
#
# ZASADA: cala logika wdrozenia i diagnostyki jest w skryptach *.sh. Skrypty
# *.ps1 sa CIENKIMI opakowaniami - znajduja Git Bash, tlumacza parametry na flagi
# i przekazuja kod wyjscia. Dzieki temu .ps1 ma ZAWSZE te same funkcje co .sh
# (blokada wdrozen, preflight, rejestr agentow, --reason, ...) i nie moze sie
# rozjechac. Nowa funkcja trafia do .sh; w .ps1 dopisz tylko parametr (albo nic:
# nieznane argumenty sa przekazywane bez zmian). Regula: AGENTS.md.
# ============================================================================

function Get-GitBash {
    # Preferuj Git Bash; pomin shimy WSL/Store (System32\bash.exe, WindowsApps),
    # ktore bez skonfigurowanej dystrybucji WSL koncza sie bledem execvpe(/bin/bash).
    $candidates = @()
    $gitCmd = (Get-Command git -ErrorAction SilentlyContinue).Source
    if ($gitCmd) {
        $gitRoot = Split-Path (Split-Path $gitCmd)      # ...\Git
        $candidates += (Join-Path $gitRoot "usr\bin\bash.exe")
        $candidates += (Join-Path $gitRoot "bin\bash.exe")
    }
    $candidates += "C:\Program Files\Git\usr\bin\bash.exe"
    $candidates += "C:\Program Files\Git\bin\bash.exe"
    $candidates += (Get-Command bash -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch 'System32|WindowsApps' } |
        Select-Object -ExpandProperty Source)
    $bashExe = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $bashExe) {
        throw "Nie znaleziono Git Bash (zainstaluj Git for Windows). Pominieto bash.exe z WSL/WindowsApps."
    }
    return $bashExe
}

function Invoke-NasBashScript {
    # Uruchamia skrypt .sh z tego katalogu przez Git Bash. Kod wyjscia jest w $LASTEXITCODE
    # - funkcja nic nie zwraca: `return` dokladal cale wyjscie basha do wartosci, ktora
    # wolajacy zjadal (brak komunikatow i falszywe rc=0).
    # stderr NIE jest przekierowywany: `docker build` pisze postep na stderr, a
    # przekierowanie w PowerShell 5.1 zamienilo by go w bledy konczace skrypt.
    param([string]$Script, [string[]]$Arguments = @())
    $ErrorActionPreference = "Continue"
    $bashExe = Get-GitBash
    $path = (Join-Path $PSScriptRoot $Script) -replace "\\", "/"
    & $bashExe $path @Arguments
}
