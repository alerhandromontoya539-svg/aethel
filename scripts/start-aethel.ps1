param(
    [string]$DataDirectory,
    [int]$Port = 8765
)
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $ProjectRoot
try {
    $AethelHome = if ($env:AETHEL_HOME) { [System.IO.Path]::GetFullPath($env:AETHEL_HOME) } else { Join-Path $env:LOCALAPPDATA 'Aethel' }
    $Python = Join-Path $AethelHome 'venv\Scripts\python.exe'
    $PointerPath = Join-Path $AethelHome 'active-release.json'
    if (Test-Path -LiteralPath $PointerPath -PathType Leaf) {
        try { $Pointer = Get-Content -LiteralPath $PointerPath -Raw | ConvertFrom-Json } catch { throw 'Active release pointer is unreadable; refusing to start.' }
        if ($Pointer.active.known_stable -ne $true -and ($Pointer.active.tests_passed -ne $true -or $Pointer.active.sandbox_verified -ne $true)) {
            throw 'Active release has no verified sandbox test record; refusing to start.'
        }
        $ReleaseRoot = [System.IO.Path]::GetFullPath((Join-Path $AethelHome 'releases'))
        $CandidatePython = [System.IO.Path]::GetFullPath([string]$Pointer.active.python)
        $LegacyPython = [System.IO.Path]::GetFullPath((Join-Path $AethelHome 'venv\Scripts\python.exe'))
        $InReleases = $CandidatePython.StartsWith($ReleaseRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)
        if (-not $InReleases -and -not $CandidatePython.Equals($LegacyPython, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'Active release interpreter is outside the versioned releases directory.'
        }
        $Python = $CandidatePython
    }
    if (-not (Test-Path -LiteralPath $Python)) {
        throw 'Install Aethel in the local application virtual environment first. See docs/INSTALLATION.md.'
    }
    $Arguments = @('-m', 'aethel')
    if ($DataDirectory) { $Arguments += @('--data-dir', $DataDirectory) }
    $Arguments += @('serve', '--port', "$Port")
    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}
