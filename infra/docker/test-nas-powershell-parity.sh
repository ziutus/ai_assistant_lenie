#!/bin/bash
# Pilnuje, by skrypty PowerShell (*.ps1) byly cienkimi opakowaniami skryptow bash
# (zasada w AGENTS.md: te same funkcje w obu wersjach). Bez NAS i bez PowerShella.
# Uruchomienie: bash infra/docker/test-nas-powershell-parity.sh
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fails=0
check() { # opis, kod (0 = ok)
    if [ "$2" -eq 0 ]; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi
}

for name in nas-deploy nas-health agent-log nas-hook-install nas-slot-minio-user; do
    ps1="$DIR/$name.ps1"; sh="$DIR/$name.sh"
    [ -f "$ps1" ] && [ -f "$sh" ]; check "$name: istnieja .ps1 i .sh" $?

    # Wrapper deleguje do .sh przez wspolna funkcje, a nie wola narzedzi wdrozenia sam.
    grep -q "Invoke-NasBashScript -Script \"$name.sh\"" "$ps1"; check "$name.ps1 deleguje do $name.sh" $?
    ! grep -nE '^\s*(docker|ssh|scp|curl(\.exe)?)\s' "$ps1" >/dev/null; check "$name.ps1 nie zawiera wlasnej logiki (docker/ssh/scp/curl)" $?

    # Kazda flaga, ktora wrapper wysyla do .sh, musi istniec w .sh.
    missing=""
    for flag in $(grep -oE '"--[a-z-]+' "$ps1" | tr -d '"' | sort -u); do
        grep -qE -- "^\s*${flag}[)=|[:space:]]|[|(\"]${flag}[)=|\"[:space:]]|\\s${flag}\)" "$sh" || missing="$missing $flag"
    done
    [ -z "$missing" ]; check "$name.ps1: wszystkie flagi istnieja w $name.sh${missing:+ (brak:$missing)}" $?
done

# Kazda flaga obslugiwana przez nas-deploy.sh ma odpowiednik w parametrach opakowania
# (albo przejdzie jako argument dalej) - ale glowne flagi musza byc nazwanymi parametrami.
for flag in skip-build compose-only sync-compose preflight-only skip-preflight force-unlock no-implied \
            reason ack-overwrite list-deploys mark-done slot release; do
    grep -q -- "\"--$flag" "$DIR/nas-deploy.ps1"; check "nas-deploy.ps1 mapuje --$flag" $?
    grep -q -- "--$flag" "$DIR/nas-deploy.sh"; check "nas-deploy.sh obsluguje --$flag" $?
done

# Nowa flaga w nas-deploy.sh bez mapowania w .ps1: ostrzezenie (przechodzi przez PassThrough).
for flag in $(grep -oE '^\s+--[a-z-]+' "$DIR/nas-deploy.sh" | tr -d ' ' | sort -u); do
    [ "$flag" = "--help" ] && continue
    grep -q -- "\"$flag" "$DIR/nas-deploy.ps1" || echo "WARN $flag nie ma nazwanego parametru w nas-deploy.ps1 (dziala przez PassThrough; rozwaz dopisanie)"
done

[ "$fails" -eq 0 ] && echo "OK" || { echo "BLEDY: $fails"; exit 1; }
