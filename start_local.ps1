# Starts DocIntel on this PC only. First run: .\start_local.ps1 -Upgrade
# -Upgrade backs up docsmvp.db, updates it, and reads the documents awaiting review again.
# -IncludeApproved (with -Upgrade) also reads approved documents again.
param([switch]$Upgrade, [switch]$IncludeApproved)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'The .venv folder is missing. See README.md.' }

foreach ($port in 8000, 3000) {
    $busy = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($busy) {
        $name = (Get-CimInstance Win32_Process -Filter "ProcessId=$($busy.OwningProcess)").CommandLine
        throw "Port $port is in use by process $($busy.OwningProcess): $name. Stop it first (Ctrl+C in its window, or: Stop-Process -Id $($busy.OwningProcess))."
    }
}

# A fixed signing key, so sign-ins survive restarts. Created once, kept in backend\.env (not committed).
$envFile = Join-Path $root 'backend\.env'
if (-not ((Test-Path $envFile) -and (Select-String -Path $envFile -Pattern '^\s*SECRET_KEY\s*=\s*\S' -Quiet))) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $key = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    Add-Content -Path $envFile -Value "SECRET_KEY=$key" -Encoding ascii
    Write-Host "Created a sign-in key in $envFile"
}

# Python and npm print warnings on stderr; only their exit codes decide failure
$ErrorActionPreference = 'Continue'

Push-Location (Join-Path $root 'backend')
try {
    $db = Join-Path $root 'docsmvp.db'
    if ($Upgrade -and (Test-Path $db)) {
        $backups = Join-Path $root 'backups'
        New-Item -ItemType Directory -Force $backups | Out-Null
        $copy = Join-Path $backups ("docsmvp_{0}.db" -f (Get-Date -Format 'yyyyMMdd_HHmmss'))
        Copy-Item $db $copy
        Write-Host "Backup: $copy"
        & $python -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw 'Database update failed. Your backup is unchanged.' }
        $extra = @(); if ($IncludeApproved) { $extra = @('--include-approved') }
        & $python scripts\reprocess_documents.py @extra
        if ($LASTEXITCODE -ne 0) { throw 'Reprocessing failed. Your backup is unchanged.' }
    }
    Start-Process $python -WorkingDirectory (Join-Path $root 'backend') -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000'
} finally { Pop-Location }

$front = Join-Path $root 'frontend'
if ($Upgrade -or -not (Test-Path (Join-Path $front '.next\BUILD_ID'))) {
    Push-Location $front
    try {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    } finally { Pop-Location }
}
Start-Process 'cmd.exe' -ArgumentList '/c', 'npm start' -WorkingDirectory $front
Write-Host 'Starting. Open http://localhost:3000 in about 20 seconds. Close the two new windows to stop.'
