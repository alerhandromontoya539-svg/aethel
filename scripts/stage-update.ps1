param(
    [Parameter(Mandatory = $true)]
    [string]$StagingPath
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$Stage = [System.IO.Path]::GetFullPath($StagingPath)
$ReleaseRoot = [System.IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'Aethel\releases'))
$LockFile = Join-Path $ProjectRoot 'requirements-win-py311.lock'
$Source = Join-Path $Stage 'source'

if (-not $Stage.StartsWith($ReleaseRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Staging must be inside the versioned Aethel releases directory.'
}
if (Test-Path -LiteralPath $Stage) {
    throw 'Staging path already exists; choose a new versioned path. Nothing was changed.'
}
if (-not (Test-Path -LiteralPath (Split-Path -Parent $Stage) -PathType Container)) {
    throw 'Create the Aethel releases directory before staging. Nothing was changed.'
}
if (-not (Test-Path -LiteralPath $LockFile -PathType Leaf)) {
    throw 'Pinned dependency lock file is missing.'
}

# This step copies and fingerprints source only. It deliberately does not create a
# venv or invoke pip: build backends and package installers can execute arbitrary
# code, and a Python virtual environment is not an OS security sandbox.
foreach ($Relative in @('src', 'tests', 'docs', 'scripts')) {
    $InputPath = Join-Path $ProjectRoot $Relative
    if (-not (Test-Path -LiteralPath $InputPath -PathType Container)) {
        throw "Required source directory is missing: $Relative"
    }
    $ReparsePoint = Get-ChildItem -LiteralPath $InputPath -Force -Recurse | Where-Object {
        ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    } | Select-Object -First 1
    if ($ReparsePoint) {
        throw "Source staging refuses reparse points: $Relative"
    }
}

New-Item -ItemType Directory -Path $Stage | Out-Null
try {
    New-Item -ItemType Directory -Path $Source | Out-Null
    foreach ($Directory in @('src', 'tests', 'docs', 'scripts')) {
        Copy-Item -LiteralPath (Join-Path $ProjectRoot $Directory) -Destination $Source -Recurse
    }
    foreach ($File in @('.gitignore', 'LICENSE', 'README.md', 'pyproject.toml', 'requirements-win-py311.lock')) {
        $InputFile = Join-Path $ProjectRoot $File
        if (Test-Path -LiteralPath $InputFile -PathType Leaf) {
            Copy-Item -LiteralPath $InputFile -Destination $Source
        }
    }

    $HashCode = @'
import hashlib, pathlib, sys
root = pathlib.Path(sys.argv[1])
digest = hashlib.sha256()
for path in sorted(item for item in root.rglob("*") if item.is_file()):
    rel = path.relative_to(root)
    if any(part in {".git", ".venv", "venv", "__pycache__", ".pytest_cache"} or part.endswith(".egg-info") for part in rel.parts):
        continue
    digest.update(rel.as_posix().encode("utf-8")); digest.update(b"\0")
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    digest.update(b"\0")
print(digest.hexdigest())
'@
    $SourceHash = (py -3.11 -c $HashCode $Source | Select-Object -Last 1).Trim()
    if ($LASTEXITCODE -ne 0 -or $SourceHash -notmatch '^[a-f0-9]{64}$') {
        throw 'Could not fingerprint the staged source tree.'
    }
    $LockHash = (Get-FileHash -LiteralPath $LockFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $Manifest = [ordered]@{
        version = 'source-snapshot'
        path = $Stage
        source = $Source
        source_sha256 = $SourceHash
        lock_sha256 = $LockHash
        created_at_utc = [DateTime]::UtcNow.ToString('o')
        preparation_only = $true
        source_verified = $false
        integrity_verified = $true
        license_reviewed = $false
        license_id = 'MIT'
        tests_passed = $false
        pip_check_passed = $false
        sandbox_verified = $false
        test_status = 'not_run_waiting_for_verified_os_sandbox'
    }
    $ManifestPath = Join-Path $Stage 'aethel-release.json'
    [System.IO.File]::WriteAllText($ManifestPath, ($Manifest | ConvertTo-Json -Depth 4), [System.Text.UTF8Encoding]::new($false))

    Write-Output "Source snapshot prepared: $Stage"
    Write-Output 'No package was installed and no candidate code was executed. Release promotion is blocked pending provenance review and OS-sandbox validation.'
}
catch {
    throw
}
