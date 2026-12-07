#requires -version 5.1
param([string]$ReleaseArchive = "")
$ErrorActionPreference = "Stop"
$modulePath = Join-Path (Split-Path -Parent $PSScriptRoot) "launcher\Workbench.psm1"
$module = Import-Module $modulePath -Force -PassThru
$testRoot = Join-Path $env:TEMP ("wl" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
$null = New-Item -ItemType Directory -Path $testRoot -ErrorAction Stop
$passed = 0

function Assert-Equal($Actual, $Expected, [string]$Message) {
    if ($Actual -cne $Expected) { throw "$Message (actual: $Actual; expected: $Expected)" }
}
function Assert-Throws([scriptblock]$Action, [string]$Message) {
    $threw = $false
    try { & $Action } catch { $threw = $true }
    if (-not $threw) { throw $Message }
}
function New-TestManifest {
    [pscustomobject]@{
        schema = 1; build_id = "0.1.0-20261129.1"; platform = "win-x64"
        archive = "releases/0.1.0-20261129.1/workbench-win-x64.zip"
        sha256 = ("a" * 64); size_bytes = 12345
    }
}

function New-ArchiveFixture([string]$Path, [string[]]$Names, [switch]$Link) {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::Open($Path, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($name in $Names) {
            $entry = $zip.CreateEntry($name)
            if ($Link) { $entry.ExternalAttributes = (40960 -shl 16) }
            $stream = $entry.Open()
            try { $stream.WriteByte(120) } finally { $stream.Dispose() }
        }
    } finally { $zip.Dispose() }
}

try {
    $manifest = New-TestManifest
    $selected = & $module { param($Value) Assert-ReleaseManifest $Value } $manifest
    Assert-Equal $selected.build_id "0.1.0-20261129.1" "The manifest must choose the build explicitly"
    $passed++
    foreach ($bad in @("../escape", "CON", "trailing.", "a/b")) {
        $value = New-TestManifest
        $value.build_id = $bad
        Assert-Throws { & $module { param($Value) Assert-ReleaseManifest $Value } $value } "Unsafe build ID was accepted"
    }
    foreach ($field in @("schema", "platform", "archive", "sha256", "size_bytes")) {
        $value = New-TestManifest
        switch ($field) {
            "schema" { $value.schema = 2 }
            "platform" { $value.platform = "linux-x64" }
            "archive" { $value.archive = "../../outside.zip" }
            "sha256" { $value.sha256 = "invalid" }
            "size_bytes" { $value.size_bytes = -1 }
        }
        Assert-Throws { & $module { param($Value) Assert-ReleaseManifest $Value } $value } "Malformed manifest was accepted"
    }
    $passed++

    $sleeping = Join-Path $testRoot 'slow worker.ps1'
    [IO.File]::WriteAllText($sleeping, 'Start-Sleep -Seconds 30')
    $watch = [Diagnostics.Stopwatch]::StartNew()
    Assert-Throws {
        & $module {
            param($Script)
            $worker = Start-WorkbenchWorker (Get-WindowsPowerShell) @('-NoProfile', '-File', $Script)
            Wait-WorkbenchWorker $worker -TimeoutSeconds 1
        } $sleeping
    } 'A timed-out worker was not cancelled'
    if ($watch.Elapsed.TotalSeconds -gt 10) { throw 'Worker cancellation exceeded its bound.' }
    $passed++

    $normalized = & $module { param($Root) ConvertTo-WorkbenchDirectory (Join-Path $Root 'sandbox\') } $testRoot
    Assert-Equal $normalized (Join-Path $testRoot 'sandbox') 'A trailing workspace separator was retained'
    $drive = [IO.Path]::GetPathRoot($testRoot)
    Assert-Equal (& $module { param($Path) ConvertTo-WorkbenchDirectory $Path } $drive) $drive 'A drive-root separator was removed'
    $passed++

    Assert-Throws {
        & $module { param($Root) Assert-WorkbenchWorkspace (Join-Path $Root 'Cache\a\reports') $Root } $testRoot
    } "A sandbox inside an application release was accepted"
    & $module { param($Root) Assert-WorkbenchWorkspace (Join-Path $Root 'Sandbox') $Root } $testRoot
    $passed++

    # Exercise CRT argument quoting with a real second PowerShell process.
    $echo = Join-Path $testRoot "arguments with spaces.ps1"
    [IO.File]::WriteAllText($echo, 'param([string]$First,[string]$Second,[string]$Third); @($First,$Second,$Third) | ConvertTo-Json -Compress')
    $expected = @("C:\a path\", 'embedded "quote"', "plain")
    $output = & $module {
        param($Script, $Values)
        $worker = Start-WorkbenchWorker (Get-WindowsPowerShell) @("-NoProfile", "-File", $Script, $Values[0], $Values[1], $Values[2])
        Wait-WorkbenchWorker $worker -TimeoutSeconds 15
    } $echo $expected
    $actual = ConvertFrom-Json -InputObject $output
    for ($i = 0; $i -lt $expected.Count; $i++) { Assert-Equal $actual[$i] $expected[$i] "Native argument did not round-trip" }
    $passed++

    $stateFile = Join-Path $testRoot "state.json"
    & $module { param($Path) Write-WorkbenchJson $Path @{ schema = 1; value = "first" }; Write-WorkbenchJson $Path @{ schema = 1; value = "second" } } $stateFile
    Assert-Equal (ConvertFrom-Json ([IO.File]::ReadAllText($stateFile))).value "second" "State replacement failed"
    $passed++

    # Exercise extraction directly: these archives intentionally have no runtime.
    $unsafeNames = @('../outside', '/absolute', 'C:/outside', 'folder\outside', 'CON.txt', 'trailing./file', 'space /file')
    $fixtureNumber = 0
    foreach ($name in $unsafeNames) {
        $fixtureNumber++
        $fixture = Join-Path $testRoot "unsafe-$fixtureNumber.zip"
        $destination = Join-Path $testRoot "unsafe-$fixtureNumber"
        New-ArchiveFixture $fixture @($name)
        Assert-Throws {
            & $module { param($Archive, $Destination) Expand-WorkbenchArchive $Archive $Destination } $fixture $destination
        } "An unsafe archive entry was accepted: $name"
    }
    $fixture = Join-Path $testRoot 'duplicate.zip'
    $destination = Join-Path $testRoot 'duplicate'
    New-ArchiveFixture $fixture @('folder/file', 'FOLDER/FILE')
    Assert-Throws {
        & $module { param($Archive, $Destination) Expand-WorkbenchArchive $Archive $Destination } $fixture $destination
    } 'Case-insensitive duplicate archive destinations were accepted'
    $fixture = Join-Path $testRoot 'link.zip'
    $destination = Join-Path $testRoot 'link'
    New-ArchiveFixture $fixture @('link') -Link
    Assert-Throws {
        & $module { param($Archive, $Destination) Expand-WorkbenchArchive $Archive $Destination } $fixture $destination
    } 'An archive symbolic link was accepted'
    $passed++

    # Corrupt archives must fail before any cache directory can be promoted.
    $feed = Join-Path $testRoot "feed"
    $cache = Join-Path $testRoot "cache"
    $relative = "releases/0.1.0-20261129.1/workbench-win-x64.zip"
    $archive = Join-Path $feed $relative
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $archive))
    [IO.File]::WriteAllText($archive, "not a release")
    $manifest = New-TestManifest
    $manifest.size_bytes = (Get-Item -LiteralPath $archive).Length
    Assert-Throws {
        & $module { param($Feed, $Cache, $Manifest) Install-WorkbenchRelease $Feed $Cache $Manifest } $feed $cache $manifest
    } "A corrupt archive was accepted"
    $cacheFolder = Join-Path $cache 'Cache'
    if ((Test-Path -LiteralPath $cacheFolder) -and @(Get-ChildItem -LiteralPath $cacheFolder -Force).Count -gt 0) { throw "A corrupt release was promoted" }
    $passed++

    # A metadata-only cache fixture tests selection/preservation without executing
    # its placeholder interpreter. Real runtime execution is tested below.
    $good = New-TestManifest
    $goodDirectory = & $module { param($Cache, $Manifest) Get-WorkbenchCacheDirectory $Cache $Manifest } $cache $good
    [void][IO.Directory]::CreateDirectory((Join-Path $goodDirectory 'python'))
    [IO.File]::WriteAllText((Join-Path $goodDirectory 'python\python.exe'), 'placeholder: never execute')
    $state = [pscustomobject]@{ schema = 1; feed_root = $feed; workspace = (Join-Path $testRoot 'sandbox'); last_good = $good }
    & $module {
        param($Cache, $Directory, $Manifest, $State)
        Write-WorkbenchJson (Join-Path $Directory 'release.json') @{ schema = 1; platform = 'win-x64'; build_id = $Manifest.build_id }
        Write-WorkbenchJson (Join-Path $Directory '.installed.json') $Manifest
        Write-WorkbenchJson (Join-Path $Cache 'bootstrap.json') $State
    } $cache $goodDirectory $good $state
    $stateHash = (Get-FileHash -LiteralPath (Join-Path $cache 'bootstrap.json') -Algorithm SHA256).Hash
    $markerHash = (Get-FileHash -LiteralPath (Join-Path $goodDirectory '.installed.json') -Algorithm SHA256).Hash
    $missing = New-TestManifest
    $missing.build_id = 'missing-release'
    $missing.archive = 'releases/missing-release/workbench-win-x64.zip'
    $missing.sha256 = ('b' * 64)
    Assert-Throws {
        & $module { param($Feed, $Cache, $Manifest) Install-WorkbenchRelease $Feed $Cache $Manifest } $feed $cache $missing
    } 'A missing archive was accepted'
    $bad = New-TestManifest
    $bad.archive = '../outside.zip'
    [IO.File]::WriteAllText((Join-Path $feed 'current.json'), (ConvertTo-Json $bad))
    Assert-Throws {
        & $module { param($Feed, $Cache) Get-WorkbenchFeed $Feed $Cache } $feed $cache
    } 'A malformed feed manifest was accepted'
    Assert-Equal (Get-FileHash -LiteralPath (Join-Path $cache 'bootstrap.json') -Algorithm SHA256).Hash $stateHash 'A failed update changed last-good state'
    Assert-Equal (Get-FileHash -LiteralPath (Join-Path $goodDirectory '.installed.json') -Algorithm SHA256).Hash $markerHash 'A failed update changed the cached release'
    $selectedCache = & $module { param($State, $Cache) Select-WorkbenchCachedRelease $State $Cache } $state $cache
    Assert-Equal $selectedCache.Directory $goodDirectory 'Failed retrieval prevented explicit cached selection'
    $mismatch = New-TestManifest
    $mismatch.size_bytes++
    Assert-Throws {
        & $module { param($Directory, $Manifest) Assert-WorkbenchCache $Directory $Manifest } $goodDirectory $mismatch
    } 'Mismatching cached metadata was accepted'
    Remove-Item -LiteralPath $goodDirectory -Recurse -Force
    $passed++

    if ($ReleaseArchive) {
        Write-Host 'Verifying real archive installation and cache reuse.'
        $source = (Resolve-Path -LiteralPath $ReleaseArchive).Path
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zip = [IO.Compression.ZipFile]::OpenRead($source)
        try {
            $reader = [IO.StreamReader]::new($zip.GetEntry("release.json").Open())
            try { $metadata = ConvertFrom-Json $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally { $zip.Dispose() }
        $manifest = [pscustomobject]@{
            schema = 1; build_id = $metadata.build_id; platform = "win-x64"
            archive = "releases/$($metadata.build_id)/workbench-win-x64.zip"
            sha256 = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant()
            size_bytes = (Get-Item -LiteralPath $source).Length
        }
        $target = Join-Path $feed $manifest.archive
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $target))
        Copy-Item -LiteralPath $source -Destination $target -Force
        $installed = & $module { param($Feed, $Cache, $Manifest) Install-WorkbenchRelease $Feed $Cache $Manifest } $feed $cache $manifest
        $before = (Get-Item -LiteralPath (Join-Path $installed "python\python.exe")).LastWriteTimeUtc.Ticks
        $again = & $module { param($Feed, $Cache, $Manifest) Install-WorkbenchRelease $Feed $Cache $Manifest } $feed $cache $manifest
        Assert-Equal $again $installed "Cached release path changed"
        Assert-Equal (Get-Item -LiteralPath (Join-Path $again "python\python.exe")).LastWriteTimeUtc.Ticks $before "An existing runtime was replaced"
        $deep = Join-Path $again 'python\Lib\site-packages\metricflow_semantics\test_helpers\semantic_manifest_yamls\extended_date_manifest\metrics\monthly_bookings_to_daily_bookings_ratio.yaml'
        if (-not [IO.File]::Exists($deep)) { throw 'A deep locked dependency path was not extracted.' }
        $passed++
    }
    Write-Host "$passed launcher checks passed."
    if (-not $ReleaseArchive) { Write-Host "Native installation/reuse checks require -ReleaseArchive with a verified build." }
} finally {
    Remove-Module $module -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue
}
