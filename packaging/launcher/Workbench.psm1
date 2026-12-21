#requires -version 5.1
Set-StrictMode -Version 2
$ErrorActionPreference = "Stop"

function Read-WorkbenchJson([string]$Path) {
    ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8))
}

function ConvertTo-WorkbenchDirectory([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path)
    $root = [IO.Path]::GetPathRoot($full)
    if ($full.Length -gt $root.Length) { return $full.TrimEnd('\') }
    return $root
}

function Get-WorkbenchCacheDirectory([string]$CacheRoot, $Manifest) {
    # Logical build IDs stay in metadata. A compact content key keeps native
    # package paths below stock PowerShell 5.1 limits; the full hash is checked.
    return (Join-Path $CacheRoot ("Cache\" + $Manifest.sha256.Substring(0, 16)))
}

function Write-WorkbenchText([string]$Path, [string]$Value) {
    $temporary = "$Path.$([Guid]::NewGuid().ToString('N')).tmp"
    try {
        $encoding = [Text.UTF8Encoding]::new($false)
        [IO.File]::WriteAllText($temporary, $Value, $encoding)
        # PowerShell 5.1 converts $null to an empty string for .NET string
        # arguments. File.Replace needs a true null to omit the backup path.
        if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $Path) }
    } finally {
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}

function Write-WorkbenchJson([string]$Path, $Value) {
    Write-WorkbenchText $Path (ConvertTo-Json -InputObject $Value -Depth 20)
}

function Assert-WorkbenchBuildId($Value) {
    if ($Value -isnot [string] -or $Value -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$' -or $Value.EndsWith('.')) {
        throw "Invalid release build ID."
    }
    if (($Value -split '\.')[0] -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$') { throw "Invalid Windows release build ID." }
}

function Assert-ReleaseManifest($Manifest) {
    if ($null -eq $Manifest -or $Manifest -isnot [pscustomobject]) { throw "Release manifest must be a JSON object." }
    foreach ($name in @('schema','build_id','platform','archive','sha256','size_bytes')) {
        if ($null -eq $Manifest.PSObject.Properties[$name]) { throw "Release manifest is missing $name." }
    }
    Assert-WorkbenchBuildId $Manifest.build_id
    if ($Manifest.schema -ne 1 -or $Manifest.platform -cne 'win-x64') { throw "Unsupported release manifest version or platform." }
    $expected = "releases/$($Manifest.build_id)/workbench-win-x64.zip"
    if ($Manifest.archive -cne $expected) { throw "Release archive must stay within its build directory." }
    if ($Manifest.sha256 -isnot [string] -or $Manifest.sha256 -cnotmatch '^[0-9a-f]{64}$') { throw "Invalid release checksum." }
    if (($Manifest.size_bytes -isnot [int] -and $Manifest.size_bytes -isnot [long]) -or $Manifest.size_bytes -le 0) {
        throw "Invalid release archive size."
    }
    return $Manifest
}

function ConvertTo-WorkbenchArgument([string]$Value) {
    # Windows CRT quoting: preserve spaces, embedded quotes, and trailing slashes.
    $quoted = [Text.StringBuilder]::new()
    [void]$quoted.Append('"')
    $slashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq '\') { $slashes++; continue }
        if ($character -eq '"') {
            [void]$quoted.Append(('\' * (2 * $slashes + 1)))
            [void]$quoted.Append('"')
        } else {
            [void]$quoted.Append(('\' * $slashes))
            [void]$quoted.Append($character)
        }
        $slashes = 0
    }
    [void]$quoted.Append(('\' * (2 * $slashes)))
    [void]$quoted.Append('"')
    return $quoted.ToString()
}

function Get-WindowsPowerShell {
    return (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe')
}

function Start-WorkbenchWorker([string]$Executable, [string[]]$Arguments) {
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $Executable
    $start.Arguments = (($Arguments | ForEach-Object { ConvertTo-WorkbenchArgument $_ }) -join ' ')
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [Text.Encoding]::UTF8
    $start.StandardErrorEncoding = [Text.Encoding]::UTF8
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $start
    [void]$process.Start()
    return [pscustomobject]@{
        Process = $process
        Output = $process.StandardOutput.ReadToEndAsync()
        ErrorOutput = $process.StandardError.ReadToEndAsync()
    }
}

function Wait-WorkbenchWorker($Worker, [int]$TimeoutSeconds = 0, [string]$ProgressPath = '', [long]$TotalBytes = 0) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    try {
        while (-not $Worker.Process.WaitForExit(100)) {
            if ($TimeoutSeconds -gt 0 -and $watch.Elapsed.TotalSeconds -ge $TimeoutSeconds) { throw "The operation timed out after $TimeoutSeconds seconds." }
            if ($ProgressPath -and [IO.File]::Exists($ProgressPath)) {
                try {
                    $progress = Read-WorkbenchJson $ProgressPath
                    $percent = 0
                    if ($TotalBytes -gt 0) { $percent = [Math]::Min(100, [int](100.0 * $progress.bytes / $TotalBytes)) }
                    Write-Progress -Activity 'Caching Report Workbench' -Status "$($progress.bytes) of $TotalBytes bytes" -PercentComplete $percent
                } catch { } # Progress writes may overlap a read; archive verification is authoritative.
            }
        }
        $standard = $Worker.Output.GetAwaiter().GetResult()
        $failureText = $Worker.ErrorOutput.GetAwaiter().GetResult()
        if ($Worker.Process.ExitCode -ne 0) { throw "Operation failed: $failureText $standard" }
        return $standard
    } finally {
        if (-not $Worker.Process.HasExited) {
            $Worker.Process.Kill()
            if (-not $Worker.Process.WaitForExit(5000)) { throw "The cancelled worker has not exited. Its partial transfer will not be used." }
        }
        $Worker.Process.Dispose()
        if ($ProgressPath) { Write-Progress -Activity 'Caching Report Workbench' -Completed }
    }
}

function Read-WorkbenchFeedDocument([string]$FeedRoot, [string]$ResultPath) {
    $manifestPath = Join-Path $FeedRoot 'current.json'
    if (([IO.FileInfo]::new($manifestPath)).Length -gt 1048576) { throw "Release manifest is too large." }
    $manifest = Assert-ReleaseManifest (Read-WorkbenchJson $manifestPath)
    $deployment = '{}'
    $defaultsPath = Join-Path $FeedRoot 'deployment.json'
    if ([IO.File]::Exists($defaultsPath)) {
        if (([IO.FileInfo]::new($defaultsPath)).Length -gt 1048576) { throw "Deployment defaults are too large." }
        $deployment = [IO.File]::ReadAllText($defaultsPath, [Text.Encoding]::UTF8)
    }
    Write-WorkbenchJson $ResultPath @{ manifest = $manifest; deployment_text = $deployment }
}

function Copy-WorkbenchArchive([string]$Source, [string]$Destination, [string]$ProgressPath) {
    $sourceStream = [IO.File]::Open($Source, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $targetStream = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $buffer = New-Object byte[] 1048576
            $copied = 0L
            $watch = [Diagnostics.Stopwatch]::StartNew()
            while (($count = $sourceStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                $targetStream.Write($buffer, 0, $count)
                $copied += $count
                if ($watch.ElapsedMilliseconds -gt 250) {
                    try { Write-WorkbenchJson $ProgressPath @{ bytes = $copied } } catch { }
                    $watch.Restart()
                }
            }
            $targetStream.Flush($true)
        } finally { $targetStream.Dispose() }
    } finally { $sourceStream.Dispose() }
}

function Get-WorkbenchFeed([string]$FeedRoot, [string]$CacheRoot) {
    $resultPath = Join-Path $CacheRoot ("Downloads\feed-" + [Guid]::NewGuid().ToString('N') + '.json')
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $resultPath))
    try {
        $worker = Start-WorkbenchWorker (Get-WindowsPowerShell) @(
            '-NoProfile', '-File', (Join-Path $PSScriptRoot 'launcher.ps1'),
            '-Operation', 'ReadFeed', '-FeedRoot', $FeedRoot, '-ResultPath', $resultPath
        )
        $null = Wait-WorkbenchWorker $worker -TimeoutSeconds 10
        $document = Read-WorkbenchJson $resultPath
        $null = Assert-ReleaseManifest $document.manifest
        return $document
    } finally {
        if ([IO.File]::Exists($resultPath)) { [IO.File]::Delete($resultPath) }
    }
}

function Expand-WorkbenchArchive([string]$Archive, [string]$Destination) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [void][IO.Directory]::CreateDirectory($Destination)
    $root = [IO.Path]::GetFullPath($Destination).TrimEnd('\') + '\'
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName
            $parts = $name -split '/'
            if ($name.StartsWith('/') -or $name.Contains('\') -or $name.Contains(':') -or $parts -contains '..') { throw "Unsafe archive entry: $name" }
            foreach ($part in $parts) {
                if ($part -eq '') { continue }
                if ($part.EndsWith('.') -or $part.EndsWith(' ') -or ($part -split '\.')[0] -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$') {
                    throw "Invalid Windows archive entry: $name"
                }
            }
            $combined = [IO.Path]::Combine($Destination, $name.Replace('/', '\'))
            if ($combined.Length -ge 260 -or (Split-Path -Parent $combined).Length -ge 248 -or ($name.EndsWith('/') -and $combined.TrimEnd('\').Length -ge 248)) {
                throw "This cache path is too long for Windows PowerShell. Reopen with -CacheRoot pointing to a shorter local directory."
            }
            $target = [IO.Path]::GetFullPath($combined)
            if (-not $target.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) -or -not $seen.Add($target.TrimEnd('\'))) { throw "Archive entry escapes or duplicates a destination: $name" }
            if ((($entry.ExternalAttributes -shr 16) -band 61440) -eq 40960) { throw "Archive links are unsupported: $name" }
            if ($name.EndsWith('/')) { [void][IO.Directory]::CreateDirectory($target); continue }
            [void][IO.Directory]::CreateDirectory((Split-Path -Parent $target))
            $stream = $entry.Open()
            try {
                $output = [IO.File]::Open($target, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
                try { $stream.CopyTo($output) } finally { $output.Dispose() }
            } finally { $stream.Dispose() }
        }
    } finally { $zip.Dispose() }
}

function Assert-WorkbenchCache([string]$Directory, $Manifest) {
    $metadata = Read-WorkbenchJson (Join-Path $Directory 'release.json')
    $marker = Read-WorkbenchJson (Join-Path $Directory '.installed.json')
    if ($metadata.schema -ne 1 -or $metadata.platform -cne 'win-x64' -or $metadata.build_id -cne $Manifest.build_id -or
        $marker.sha256 -cne $Manifest.sha256 -or $marker.size_bytes -ne $Manifest.size_bytes -or
        -not [IO.File]::Exists((Join-Path $Directory 'python\python.exe'))) {
        throw "Cached release is incomplete or does not match the selected build."
    }
}

function Install-WorkbenchRelease([string]$FeedRoot, [string]$CacheRoot, $Manifest) {
    $null = Assert-ReleaseManifest $Manifest
    $directory = Get-WorkbenchCacheDirectory $CacheRoot $Manifest
    if ([IO.Directory]::Exists($directory)) { Assert-WorkbenchCache $directory $Manifest; return $directory }
    do { $staging = Join-Path $CacheRoot ("Downloads\" + [Guid]::NewGuid().ToString('N').Substring(0, 8)) }
    while ([IO.Directory]::Exists($staging))
    [void][IO.Directory]::CreateDirectory($staging)
    try {
        $archive = Join-Path $staging 'release.zip.part'
        $progressPath = Join-Path $staging 'progress.json'
        $worker = Start-WorkbenchWorker (Get-WindowsPowerShell) @(
            '-NoProfile', '-File', (Join-Path $PSScriptRoot 'launcher.ps1'), '-Operation', 'CopyArchive',
            '-Source', (Join-Path $FeedRoot $Manifest.archive), '-Destination', $archive, '-ProgressPath', $progressPath
        )
        $null = Wait-WorkbenchWorker $worker -ProgressPath $progressPath -TotalBytes $Manifest.size_bytes
        if ((Get-Item -LiteralPath $archive).Length -ne $Manifest.size_bytes -or
            (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -cne $Manifest.sha256) {
            throw "Release download failed size/checksum verification."
        }
        $payload = Join-Path $staging 'p'
        Expand-WorkbenchArchive $archive $payload
        $metadata = Read-WorkbenchJson (Join-Path $payload 'release.json')
        if ($metadata.schema -ne 1 -or $metadata.platform -cne 'win-x64' -or $metadata.build_id -cne $Manifest.build_id) { throw "Downloaded release identity does not match the manifest." }
        $worker = Start-WorkbenchWorker (Join-Path $payload 'python\python.exe') @(
            '-I', '-B', '-X', 'utf8', '-m', 'report_workbench.packaging_smoke', '--imports-only',
            '--release', $payload, '--workspace', (Join-Path $staging 'verification-sandbox'), '--receipt', (Join-Path $staging 'verification.json')
        )
        # First-use imports can be slow in a freshly extracted Windows runtime.
        # This runs once per installed release, never on ordinary cache reuse.
        $null = Wait-WorkbenchWorker $worker -TimeoutSeconds 300
        Write-WorkbenchJson (Join-Path $payload '.installed.json') $Manifest
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $directory))
        [IO.Directory]::Move($payload, $directory)
        return $directory
    } finally {
        if ([IO.Directory]::Exists($staging)) { Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Get-WorkbenchReady([string]$Workspace) {
    try {
        $path = Join-Path $Workspace '.workbench-endpoint.json'
        if (-not [IO.File]::Exists($path) -or ([IO.FileInfo]::new($path)).Length -gt 1048576) { return $null }
        $endpoint = Read-WorkbenchJson $path
        if ($endpoint.schema -ne 1 -or ($endpoint.port -isnot [int] -and $endpoint.port -isnot [long]) -or $endpoint.port -lt 1 -or $endpoint.port -gt 65535) { return $null }
        $url = "http://127.0.0.1:$($endpoint.port)"
        $request = [Net.HttpWebRequest]::Create("$url/api/health")
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 1000
        $request.ReadWriteTimeout = 1000
        $request.KeepAlive = $false
        $response = $request.GetResponse()
        try {
            $reader = [IO.StreamReader]::new($response.GetResponseStream(), [Text.Encoding]::UTF8)
            try { $health = ConvertFrom-Json $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally { $response.Dispose() }
        if ($health.status -cne 'ready' -or $health.pid -ne $endpoint.pid -or
            $health.instance_id -cne $endpoint.instance_id -or $health.build_id -cne $endpoint.build_id -or
            $health.sandbox -cne $endpoint.sandbox -or
            -not [string]::Equals((ConvertTo-WorkbenchDirectory $health.sandbox), (ConvertTo-WorkbenchDirectory $Workspace), [StringComparison]::OrdinalIgnoreCase)) { return $null }
        return [pscustomobject]@{ Url = $url; Pid = $health.pid; BuildId = $health.build_id; InstanceId = $health.instance_id }
    } catch { return $null }
}

function Stop-WorkbenchOwnedProcess($Process) {
    if ($null -eq $Process -or $Process.HasExited) { return }
    # The handle comes only from this launch. Kill the owned startup tree, never
    # the process referenced by an old endpoint or another analyst's session.
    $worker = Start-WorkbenchWorker (Join-Path $env:SystemRoot 'System32\taskkill.exe') @('/PID', [string]$Process.Id, '/T', '/F')
    try { $null = Wait-WorkbenchWorker $worker -TimeoutSeconds 10 }
    catch { if (-not $Process.HasExited) { $Process.Kill() } }
    if (-not $Process.WaitForExit(5000)) { throw "The owned startup process has not exited. Wait for it to stop before reopening this sandbox." }
}

function Start-WorkbenchApplication([string]$Directory, [string]$Workspace, [string]$CacheRoot, $Manifest) {
    Assert-WorkbenchCache $Directory $Manifest
    [void][IO.Directory]::CreateDirectory((Join-Path $CacheRoot 'Logs'))
    $log = Join-Path $CacheRoot ("Logs\startup-" + [Guid]::NewGuid().ToString('N') + '.log')
    $arguments = @(
        '-I', '-B', '-X', 'utf8', '-m', 'report_workbench.ui', '--workspace', $Workspace,
        '--port', '0', '--no-browser', '--startup-log', $log
    )
    $deployment = Join-Path $CacheRoot 'deployment.json'
    if ([IO.File]::Exists($deployment)) { $arguments += @('--deployment', $deployment) }
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = Join-Path $Directory 'python\python.exe'
    $start.Arguments = (($arguments | ForEach-Object { ConvertTo-WorkbenchArgument $_ }) -join ' ')
    $start.UseShellExecute = $true
    $start.WorkingDirectory = $CacheRoot
    $process = [Diagnostics.Process]::Start($start)
    if ($null -eq $process) { throw "Windows could not start Report Workbench." }
    try {
        $watch = [Diagnostics.Stopwatch]::StartNew()
        while ($watch.Elapsed.TotalSeconds -lt 90) {
            $ready = Get-WorkbenchReady $Workspace
            if ($null -ne $ready) {
                if ($ready.Pid -eq $process.Id -and $ready.BuildId -ceq $Manifest.build_id) { return $ready }
                # A source-development launch may have acquired the same sandbox
                # between discovery and startup. Its healthy owner wins.
                if ($process.HasExited -and $process.ExitCode -eq 0) { return $ready }
            }
            if ($process.HasExited) { throw "Report Workbench exited during startup. See $log" }
            Start-Sleep -Milliseconds 100
        }
        throw "Report Workbench did not become ready within 90 seconds. See $log"
    } catch {
        Stop-WorkbenchOwnedProcess $process
        throw
    } finally { $process.Dispose() }
}

function Initialize-WorkbenchLauncher([string]$CacheRoot, [string]$Workspace, [switch]$NoShortcut) {
    $local = Join-Path $CacheRoot 'Launcher'
    [void][IO.Directory]::CreateDirectory($local)
    foreach ($name in @('launcher.ps1', 'Workbench.psm1')) {
        $source = Join-Path $PSScriptRoot $name
        $target = Join-Path $local $name
        if ([IO.File]::Exists($target)) {
            if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -cne (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash) {
                throw "The cached bootstrap differs from this deployment. A bootstrap update must be performed separately."
            }
        } else { [IO.File]::Copy($source, $target, $false) }
    }
    $command = '@echo off' + "`r`n" + 'setlocal' + "`r`n" +
        '"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -File "%~dp0launcher.ps1" -CacheRoot "%~dp0.." %*' + "`r`n" +
        'if errorlevel 1 pause' + "`r`n"
    $commandPath = Join-Path $local 'Open Workbench.cmd'
    if (-not [IO.File]::Exists($commandPath)) { [IO.File]::WriteAllText($commandPath, $command, [Text.UTF8Encoding]::new($false)) }
    if (-not $NoShortcut) {
        $desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
        if ($desktop -and [IO.Directory]::Exists($desktop)) {
            $shell = New-Object -ComObject WScript.Shell
            try {
                $shortcut = $shell.CreateShortcut((Join-Path $desktop 'Report Workbench.lnk'))
                try {
                    $shortcut.TargetPath = $commandPath
                    $shortcut.Arguments = '-Workspace ' + (ConvertTo-WorkbenchArgument $Workspace)
                    $shortcut.WorkingDirectory = $CacheRoot
                    $shortcut.Description = 'Open Report Workbench using the current or explicitly selected cached release'
                    $shortcut.Save()
                } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shortcut) }
            } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell) }
        }
    }
}

function Get-WorkbenchState([string]$CacheRoot) {
    $path = Join-Path $CacheRoot 'bootstrap.json'
    if (-not [IO.File]::Exists($path)) { return [pscustomobject]@{ schema = 1; feed_root = ''; workspace = ''; last_good = $null } }
    $state = Read-WorkbenchJson $path
    if ($state -isnot [pscustomobject] -or $state.schema -ne 1) { throw "Invalid local bootstrap state." }
    foreach ($name in @('feed_root','workspace','last_good')) {
        if ($null -eq $state.PSObject.Properties[$name]) { throw "Local bootstrap state is missing $name." }
    }
    return $state
}

function Enter-WorkbenchLaunchLock([string]$CacheRoot) {
    $deadline = [DateTime]::UtcNow.AddSeconds(120)
    while ($true) {
        try { return [IO.File]::Open((Join-Path $CacheRoot '.bootstrap.lock'), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None) }
        catch [IO.IOException] {
            if ([DateTime]::UtcNow -ge $deadline) { throw "Another Report Workbench launch is still in progress. Its transfer has been left running." }
            Start-Sleep -Milliseconds 100
        }
    }
}

function Select-WorkbenchCachedRelease($State, [string]$CacheRoot) {
    if ($null -eq $State.last_good) { throw "No successfully started cached release is available. Reconnect to the deployment share for the first launch." }
    $manifest = Assert-ReleaseManifest $State.last_good
    $directory = Get-WorkbenchCacheDirectory $CacheRoot $manifest
    Assert-WorkbenchCache $directory $manifest
    return [pscustomobject]@{ Directory = $directory; Manifest = $manifest }
}

function Assert-WorkbenchWorkspace([string]$Workspace, [string]$CacheRoot) {
    $candidate = ConvertTo-WorkbenchDirectory $Workspace
    if ($candidate.StartsWith('\\')) { throw "Use a local sandbox for working databases and run data." }
    foreach ($name in @('Cache', 'Downloads', 'Launcher')) {
        $protected = ConvertTo-WorkbenchDirectory (Join-Path $CacheRoot $name)
        if ([string]::Equals($candidate, $protected, [StringComparison]::OrdinalIgnoreCase) -or
            $candidate.StartsWith(($protected + '\'), [StringComparison]::OrdinalIgnoreCase)) {
            throw "The analyst sandbox must be outside cached application and launcher folders."
        }
    }
}

function Start-Workbench(
    [string]$FeedRoot = '', [string]$Workspace = '', [string]$CacheRoot = '',
    [switch]$UseCached, [switch]$NoBrowser, [switch]$NoShortcut, [switch]$NonInteractive
) {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or -not [Environment]::Is64BitOperatingSystem) { throw "Report Workbench requires Windows x64." }
    if (-not $CacheRoot) { $CacheRoot = Join-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)) 'ReportWorkbench' }
    $CacheRoot = ConvertTo-WorkbenchDirectory $CacheRoot
    if ($CacheRoot.StartsWith('\\')) { throw "Use a local directory for the application cache." }
    [void][IO.Directory]::CreateDirectory($CacheRoot)
    $launchLock = Enter-WorkbenchLaunchLock $CacheRoot
    try {
        $state = Get-WorkbenchState $CacheRoot
        if (-not $Workspace) { $Workspace = $state.workspace }
        if (-not $Workspace) { $Workspace = Join-Path $CacheRoot 'Sandbox' }
        $Workspace = ConvertTo-WorkbenchDirectory $Workspace
        Assert-WorkbenchWorkspace $Workspace $CacheRoot
        if ($FeedRoot) { $state.feed_root = ConvertTo-WorkbenchDirectory $FeedRoot }
        if (-not $state.feed_root -and -not $UseCached) { throw "No deployment share is configured. Start Open Workbench.cmd from the deployment folder once." }
        Initialize-WorkbenchLauncher $CacheRoot $Workspace -NoShortcut:$NoShortcut
        $state.workspace = $Workspace
        Write-WorkbenchJson (Join-Path $CacheRoot 'bootstrap.json') $state
        $ready = Get-WorkbenchReady $Workspace
        if ($null -ne $ready) {
            Write-Host "This sandbox is already running build $($ready.BuildId). Updates apply after it closes."
            if (-not $NoBrowser) { Start-Process $ready.Url }
            return $ready
        }
        $candidate = $null
        if ($UseCached) { $candidate = Select-WorkbenchCachedRelease $state $CacheRoot }
        else {
            try {
                $document = Get-WorkbenchFeed $state.feed_root $CacheRoot
                $manifest = Assert-ReleaseManifest $document.manifest
                $directory = Install-WorkbenchRelease $state.feed_root $CacheRoot $manifest
                Write-WorkbenchText (Join-Path $CacheRoot 'deployment.json') $document.deployment_text
                $candidate = [pscustomobject]@{ Directory = $directory; Manifest = $manifest }
            } catch {
                Write-Host "Could not load the deployment release: $($_.Exception.Message)"
                if ($null -eq $state.last_good) { throw }
                if ($NonInteractive) { throw "A cached build is available. Reopen with -UseCached to select it explicitly." }
                $answer = Read-Host "Open the last successfully started cached build $($state.last_good.build_id)? [y/N]"
                if ($answer -notmatch '^(y|yes)$') { throw "Launch cancelled. Your sandbox and cached releases are intact." }
                $candidate = Select-WorkbenchCachedRelease $state $CacheRoot
            }
        }
        $ready = Start-WorkbenchApplication $candidate.Directory $Workspace $CacheRoot $candidate.Manifest
        if ($ready.BuildId -ceq $candidate.Manifest.build_id) {
            $state.last_good = $candidate.Manifest
            Write-WorkbenchJson (Join-Path $CacheRoot 'bootstrap.json') $state
        }
        if (-not $NoBrowser) { Start-Process $ready.Url }
        Write-Host "Report Workbench build $($ready.BuildId): $($ready.Url)"
        return $ready
    } finally { $launchLock.Dispose() }
}

Export-ModuleMember -Function Start-Workbench, Read-WorkbenchFeedDocument, Copy-WorkbenchArchive
