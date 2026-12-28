# Shows the Messages page on this computer with made-up people and messages.
# One line, from any folder:
#   powershell -ExecutionPolicy Bypass -File <repo>\scripts\demo-messages.ps1
# It builds the web app into a temporary folder, starts the hub on its own port
# with its own database and no real email, and deletes the folder when you stop
# it with Ctrl+C. What it does in detail: scripts/demo_messages.py.
param([int]$Port = 8790)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$work = Join-Path ([IO.Path]::GetTempPath()) "taskflow-messages-demo-$Port"

# Look first: a second start must not delete the folder of a running demo.
$busy = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
    Where-Object { $_.Port -eq $Port }
if ($busy) { throw "Port $Port is in use. Is the demo running already? Pick another with -Port 8791." }
if (Test-Path $work) { Remove-Item -Recurse -Force $work }

# Python with the backend packages: this checkout's, or the main checkout's next to it.
$python = @("$root\backend\.venv\Scripts\python.exe", "$root\..\QaderProgrammers\backend\.venv\Scripts\python.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $python) {
    Write-Host 'Installing the backend packages once...'
    python -m venv "$root\backend\.venv"
    $python = "$root\backend\.venv\Scripts\python.exe"
    & $python -m pip install -q -r "$root\backend\requirements.txt"
    if ($LASTEXITCODE) { throw 'pip install failed.' }
}

$oldApi = $env:VITE_API_URL
Push-Location "$root\frontend"
try {
    if (-not (Test-Path node_modules)) {
        Write-Host 'Installing the web packages once...'
        npm ci --no-audit --no-fund
        if ($LASTEXITCODE) { throw 'npm ci failed.' }
    }
    Write-Host 'Building the web app (about 20 seconds)...'
    # The demo serves pages and API from one address.
    $env:VITE_API_URL = ''
    node node_modules/vite/bin/vite.js build --outDir "$work\web" --emptyOutDir --logLevel error
    if ($LASTEXITCODE) { throw 'The web app did not build.' }
} finally {
    $env:VITE_API_URL = $oldApi
    Pop-Location
}

try {
    & $python "$root\scripts\demo_messages.py" --port $Port --web "$work\web"
} finally {
    if (Test-Path $work) { Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue }
}
