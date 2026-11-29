param(
    [Parameter(Mandatory=$true)][string]$BuildId,
    [string]$Output = "",
    [string]$RuntimeArchive = "",
    [string]$StagingRoot = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    $arguments = @("run", "--locked", "python", "tools/build_release.py", "--build-id", $BuildId)
    if ($Output) { $arguments += @("--output", $Output) }
    if ($RuntimeArchive) { $arguments += @("--runtime-archive", $RuntimeArchive) }
    if ($StagingRoot) { $arguments += @("--staging-root", $StagingRoot) }
    & uv @arguments
    if ($LASTEXITCODE -ne 0) { throw "Windows release build failed (exit $LASTEXITCODE)." }
} finally {
    Pop-Location
}
