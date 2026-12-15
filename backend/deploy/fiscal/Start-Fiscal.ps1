param(
    [string]$ListenAddress = '127.0.0.1',
    [int]$Port = 8001,
    [string]$SeedPath,
    [string]$Python = '>=3.12'
)

$ErrorActionPreference = 'Stop'
$backend = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$local = Join-Path $backend '.fiscal-local'
if (-not $env:FISCAL_READ_TOKEN) {
    throw 'Set FISCAL_READ_TOKEN in this shell using the project secret channel before starting.'
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'Install uv or launch with a Python virtual environment as documented.' }
if (-not $env:FISCAL_DB_PATH) { $env:FISCAL_DB_PATH = Join-Path $local 'reviewed.sqlite' }
$env:FISCAL_DB_PATH = [IO.Path]::GetFullPath($env:FISCAL_DB_PATH)
if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $local 'uv-cache' }
$env:UV_PYTHON_DOWNLOADS = 'never'
if (-not (Test-Path -LiteralPath $env:FISCAL_DB_PATH -PathType Leaf)) {
    if (-not $SeedPath) { throw 'Supply -SeedPath pointing to the team-authorized reviewed.sqlite.' }
    uv run --no-project --python $Python python (Join-Path $PSScriptRoot 'init_db.py') $SeedPath $env:FISCAL_DB_PATH
    if ($LASTEXITCODE) { throw 'Fiscal database initialization failed.' }
}
Push-Location -LiteralPath $backend
try {
    uv run --no-project --python $Python --with-requirements 'deploy/fiscal/requirements.txt' uvicorn src.community.fiscal_knowledge.service:app --host $ListenAddress --port $Port
    if ($LASTEXITCODE) { throw "Fiscal API exited with code $LASTEXITCODE." }
} finally {
    Pop-Location
}
