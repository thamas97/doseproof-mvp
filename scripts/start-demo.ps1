param(
    [switch]$VulnerableOnly,
    [switch]$MonitorOnly,
    [switch]$NoFuxa,
    [switch]$FreshDb
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    $py = 'python'
}

$argsList = @((Join-Path $root 'scripts\start_demo.py'))
if ($VulnerableOnly) { $argsList += '--vulnerable-only' }
if ($MonitorOnly) { $argsList += '--monitor-only' }
if ($NoFuxa) { $argsList += '--no-fuxa' }
if ($FreshDb) { $argsList += '--fresh-db' }

& $py @argsList
