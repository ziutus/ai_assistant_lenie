[CmdletBinding()]
param(
    [string]$Version = '0.32.3',
    # Only this address may reach the exporter (Windows Firewall rule): the NAS with Prometheus.
    [string]$NasAddress = '192.168.200.7',
    [int]$Port = 9182,
    # Download and verify the installer, install nothing (no administrator rights needed).
    [switch]$DownloadOnly,
    [switch]$Uninstall
)

# Installs windows_exporter on a development machine for the NAS monitoring (ADR-044).
# Safe to re-run (also upgrades). Runbook: docs/deployment/nas/monitoring.md

$ErrorActionPreference = 'Stop'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $DownloadOnly -and -not $isAdmin) {
    [Console]::Error.WriteLine('Run this script in PowerShell started as administrator.')
    exit 2
}

if ($Uninstall) {
    $entry = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*' |
        Where-Object { $_.DisplayName -eq 'windows_exporter' }
    if (-not $entry) { Write-Host 'windows_exporter is not installed.'; exit 0 }
    $p = Start-Process msiexec.exe -ArgumentList "/x $($entry.PSChildName) /qn /norestart" -Wait -PassThru
    exit $p.ExitCode
}

# A new empty directory for the download.
$dir = Join-Path $env:TEMP ('windows_exporter-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $dir | Out-Null
$name = "windows_exporter-$Version-amd64.msi"
$base = "https://github.com/prometheus-community/windows_exporter/releases/download/v$Version"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'
Invoke-WebRequest -UseBasicParsing "$base/$name" -OutFile (Join-Path $dir $name)
Invoke-WebRequest -UseBasicParsing "$base/sha256sums.txt" -OutFile (Join-Path $dir 'sha256sums.txt')

$line = Get-Content (Join-Path $dir 'sha256sums.txt') | Where-Object { $_ -match ([regex]::Escape($name) + '$') }
$expected = ("$line" -split '\s+')[0]
$actual = (Get-FileHash (Join-Path $dir $name) -Algorithm SHA256).Hash
if (-not $expected -or $actual -ne $expected) {
    [Console]::Error.WriteLine("SHA-256 mismatch for $name - not installing. Files kept in $dir")
    exit 1
}
Write-Host "Downloaded and verified: $(Join-Path $dir $name)"
if ($DownloadOnly) { exit 0 }

# The process collector publishes full command lines by default. They can hold keys, and Prometheus has no
# login, so that label is switched off. Only the listed processes are reported.
$include = '(?i)(claude|codex|node|python|bash|git|powershell|pwsh|code|chrome|docker.*|vmmem.*|trufflehog|gitleaks)(\.exe)?'
$extra = "--no-collector.process.cmdline --collector.process.include=$include"
$log = Join-Path $dir 'install.log'
$msiArgs = @(
    '/i', "`"$(Join-Path $dir $name)`"", '/qn', '/norestart', '/l*v', "`"$log`"",
    'ENABLED_COLLECTORS=cpu,memory,pagefile,logical_disk,net,os,system,process',
    "LISTEN_PORT=$Port",
    'ADDLOCAL=FirewallException',
    "REMOTE_ADDR=$NasAddress",
    "EXTRA_FLAGS=`"$extra`""
) -join ' '
$p = Start-Process msiexec.exe -ArgumentList $msiArgs -Wait -PassThru
if ($p.ExitCode -notin 0, 3010) {
    [Console]::Error.WriteLine("msiexec failed with exit code $($p.ExitCode), log: $log")
    exit $p.ExitCode
}

Start-Sleep -Seconds 10
$metrics = (Invoke-WebRequest -UseBasicParsing "http://localhost:$Port/metrics").Content
foreach ($metric in 'windows_cpu_time_total', 'windows_memory_', 'windows_process_') {
    if ($metrics -notmatch "(?m)^$metric") { Write-Warning "No $metric metrics - check the service log (Event Viewer)." }
}
if ($metrics -match 'cmdline="[^"]') {
    Stop-Service windows_exporter
    [Console]::Error.WriteLine('Command lines are visible in the metrics. The service was stopped.')
    exit 1
}
Write-Host "windows_exporter is running on port $Port, reachable from $NasAddress."
Write-Host "Check http://${NasAddress}:9090/targets - the 'windows' target should be up within a minute."
