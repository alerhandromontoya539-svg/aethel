param(
    [Parameter(Mandatory = $true)]
    [string]$Destination,
    [string]$DataDirectory
)
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $env:LOCALAPPDATA 'Aethel\venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) { throw 'Local application virtual environment not found.' }
$Arguments = @('-m', 'aethel')
if ($DataDirectory) { $Arguments += @('--data-dir', $DataDirectory) }
$Arguments += @('backup', $Destination)
& $Python @Arguments
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
