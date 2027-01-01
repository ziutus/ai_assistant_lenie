# Load probe of the hook timing (scripts/hook-timing.sh), Windows only. Runs in the background because it takes
# several seconds, and appends one line to hooks-load.jsonl, joined with hooks.jsonl by the run id.
param([Parameter(Mandatory = $true)][string]$Run, [Parameter(Mandatory = $true)][string]$Log)

$ErrorActionPreference = 'Stop'
$cpu = [int](Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average
$procs = @(Get-CimInstance Win32_Process -Filter "Name='claude.exe' OR Name='codex.exe'")
# Claude Code sessions: without the desktop app (WindowsApps) and without the child processes of a session.
$claude = @($procs | Where-Object { $_.Name -eq 'claude.exe' -and $_.ExecutablePath -notlike '*\WindowsApps\*' })
$ids = @($claude | ForEach-Object { $_.ProcessId })
$sessions = @($claude | Where-Object { $ids -notcontains $_.ParentProcessId }).Count
$codex = @($procs | Where-Object { $_.Name -eq 'codex.exe' }).Count
$line = '{{"run":"{0}","cpu":{1},"claude":{2},"codex":{3}}}' -f $Run, $cpu, $sessions, $codex
[IO.File]::AppendAllText($Log, $line + "`n")
