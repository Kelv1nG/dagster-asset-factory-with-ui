param(
    [Parameter(Mandatory=$true)][string]$ReleaseRoot,
    [string]$Workspace = "",
    [string]$Receipt = ""
)
$ErrorActionPreference = "Stop"
$release = (Resolve-Path -LiteralPath $ReleaseRoot).Path
$python = Join-Path $release "python\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "The release has no bundled python\python.exe."
}
$identity = [Guid]::NewGuid().ToString("N")
if (-not $Workspace) { $Workspace = Join-Path $env:TEMP "ReportWorkbenchAcceptance-$identity" }
if (-not $Receipt) { $Receipt = Join-Path $env:TEMP "ReportWorkbenchAcceptance-$identity.json" }
& $python -I -B -X utf8 -m report_workbench.packaging_smoke --release $release --workspace $Workspace --receipt $Receipt
if ($LASTEXITCODE -ne 0) { throw "Native acceptance failed (exit $LASTEXITCODE)." }
Write-Host "Acceptance receipt: $Receipt"
