#requires -version 5.1
param(
    [Parameter(Mandatory=$true)][string]$FirstArchive,
    [string]$SecondArchive = '',
    [string]$NetworkTestRoot = '',
    [string]$Receipt = ''
)
$ErrorActionPreference = 'Stop'
$modulePath = Join-Path (Split-Path -Parent $PSScriptRoot) 'launcher\Workbench.psm1'
$module = Import-Module $modulePath -Force -PassThru
$identity = [Guid]::NewGuid().ToString('N')
$tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\', '/') + '\'
$testRoot = [IO.Path]::GetFullPath((Join-Path $env:TEMP ("wd" + $identity.Substring(0, 8))))
if (-not $testRoot.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'The delivery test root must remain inside the temporary directory.' }
$null = New-Item -ItemType Directory -Path $testRoot -ErrorAction Stop
$feed = Join-Path $testRoot 'deployment feed'
if ($NetworkTestRoot) {
    if (-not $NetworkTestRoot.StartsWith('\\')) { throw 'NetworkTestRoot must be a writable UNC test share, not the live deployment folder.' }
    $networkRoot = [IO.Path]::GetFullPath($NetworkTestRoot).TrimEnd('\', '/') + '\'
    $feed = [IO.Path]::GetFullPath((Join-Path $NetworkTestRoot ("wa" + $identity.Substring(0, 12))))
    if (-not $feed.StartsWith($networkRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'The network test feed must remain inside the named test share.' }
} else {
    $feed = [IO.Path]::GetFullPath($feed)
    if (-not $feed.StartsWith($testRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'The test feed must remain inside the delivery test root.' }
}
if (-not $Receipt) { $Receipt = Join-Path $env:TEMP "WorkbenchDelivery-$identity.json" }
$cache = Join-Path $testRoot 'local cache'
$sandbox = Join-Path $testRoot 'first sandbox'
$otherSandbox = Join-Path $testRoot 'second sandbox'
$publisher = Join-Path $testRoot 'p'
$checks = [ordered]@{
    fresh_install = 'not_run'; duplicate_launch = 'not_run'; independent_sandboxes = 'not_run'
    report_execution = 'not_run'; update_started_during_run = 'not_run'; active_version_reused = 'not_run'
    reopen_current = 'not_run'; settings_preserved = 'not_run'; saved_report_compatible = 'not_run'
    offline_cached_launcher = 'not_run'; rollback_after_close = 'not_run'; rollback_report_run = 'not_run'; unc_feed = 'not_run'
}
$publisherPython = ''
$publisherModule = ''
$movedFeed = ''

function Assert-Delivery($Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function Invoke-Maintainer([string[]]$Arguments) {
    Write-Host "Maintainer operation: $($Arguments[0])"
    $null = & $script:publisherPython -I -B -X utf8 -m $script:publisherModule @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Maintainer command failed: $Arguments" }
}
function Get-Ready([string]$Directory) {
    & $script:module { param($Path) Get-WorkbenchReady $Path } $Directory
}
function Open-TestWorkbench([string]$Directory, [switch]$Offline) {
    Write-Host "Opening test sandbox: $Directory (cached: $Offline)"
    $entry = Join-Path $script:feed 'launcher.ps1'
    $arguments = @('-NoProfile', '-File', $entry, '-FeedRoot', $script:feed)
    if ($Offline) {
        $entry = Join-Path $script:cache 'Launcher\launcher.ps1'
        $arguments = @('-NoProfile', '-File', $entry, '-UseCached')
    }
    $arguments += @('-CacheRoot', $script:cache, '-Workspace', $Directory, '-NoBrowser', '-NoShortcut', '-NonInteractive')
    $null = & $script:module {
        param($Values)
        $worker = Start-WorkbenchWorker (Get-WindowsPowerShell) $Values
        Wait-WorkbenchWorker $worker -TimeoutSeconds 1200
    } $arguments
    $ready = Get-Ready $Directory
    if ($null -eq $ready) { throw 'The launcher returned without a matching healthy application.' }
    return $ready
}
function Close-TestWorkbench([string]$Directory) {
    $ready = Get-Ready $Directory
    if ($null -ne $ready) {
        # Only unique sandboxes created by this test are eligible for cleanup.
        Assert-Delivery ($Directory.StartsWith($script:testRoot, [StringComparison]::OrdinalIgnoreCase)) 'Refusing to stop a process outside the test sandbox.'
        $process = [Diagnostics.Process]::GetProcessById($ready.Pid)
        try { & $script:module { param($Owned) Stop-WorkbenchOwnedProcess $Owned } $process }
        finally { $process.Dispose() }
    }
}
function Invoke-LocalApi([string]$Url, [string]$Method = 'GET', $Body = $null) {
    $request = [Net.HttpWebRequest]::Create($Url)
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = 30000
    $request.Method = $Method
    if ($null -ne $Body) {
        $bytes = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $Body -Depth 20))
        $request.ContentType = 'application/json'
        $request.ContentLength = $bytes.Length
        $stream = $request.GetRequestStream()
        try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
    }
    try { $response = $request.GetResponse() }
    catch {
        $failure = $_.Exception
        while ($null -ne $failure -and $failure -isnot [Net.WebException]) { $failure = $failure.InnerException }
        if ($null -ne $failure -and $null -ne $failure.Response) {
            $reader = [IO.StreamReader]::new($failure.Response.GetResponseStream(), [Text.Encoding]::UTF8)
            try { $details = $reader.ReadToEnd() } finally { $reader.Dispose(); $failure.Response.Dispose() }
            throw "$Method $Url failed: $details"
        }
        throw
    }
    try {
        $reader = [IO.StreamReader]::new($response.GetResponseStream(), [Text.Encoding]::UTF8)
        try { return (ConvertFrom-Json $reader.ReadToEnd()) } finally { $reader.Dispose() }
    } finally { $response.Dispose() }
}
function Wait-TestRun([string]$Url, [string]$RunId) {
    $deadline = [DateTime]::UtcNow.AddSeconds(180)
    while ($true) {
        $finished = @(Invoke-LocalApi "$Url/api/runs") | Where-Object { $_.id -ceq $RunId } | Select-Object -First 1
        if ($finished.status -eq 'SUCCESS') { return $finished }
        if ($finished.status -in @('FAILURE','INTERRUPTED') -or [DateTime]::UtcNow -ge $deadline) { throw "The report did not complete successfully: $($finished.console)" }
        Start-Sleep -Milliseconds 250
    }
}

try {
    $first = (Resolve-Path -LiteralPath $FirstArchive).Path
    & $module { param($Archive,$Directory) Expand-WorkbenchArchive $Archive $Directory } $first $publisher
    $metadata = ConvertFrom-Json ([IO.File]::ReadAllText((Join-Path $publisher 'release.json')))
    $firstId = $metadata.build_id
    $publisherPython = Join-Path $publisher 'python\python.exe'
    $publisherModule = 'report_workbench.releases'
    if (@($metadata.wheels | Where-Object { $_.name -ceq 'my-project' }).Count -gt 0) { $publisherModule = 'my_project.releases' }
    Invoke-Maintainer @('init', '--feed', $feed)
    Invoke-Maintainer @('publish', '--archive', $first, '--feed', $feed)
    $initial = Open-TestWorkbench ($sandbox + '\')
    Assert-Delivery ($initial.BuildId -ceq $firstId) 'The initial release identity is wrong.'
    $checks.fresh_install = 'passed'
    $again = Open-TestWorkbench $sandbox
    Assert-Delivery ($again.Pid -eq $initial.Pid -and $again.InstanceId -ceq $initial.InstanceId) 'A duplicate launch replaced the active process.'
    $checks.duplicate_launch = 'passed'
    $other = Open-TestWorkbench $otherSandbox
    Assert-Delivery ($other.Pid -ne $initial.Pid -and $other.Url -cne $initial.Url) 'Independent sandboxes did not receive separate instances and ports.'
    Close-TestWorkbench $otherSandbox
    $checks.independent_sandboxes = 'passed'
    $null = Invoke-LocalApi "$($initial.Url)/api/settings" 'PUT' @{ shared_reports_path = $null; default_location = 'local' }
    $settingsHash = (Get-FileHash -LiteralPath (Join-Path $sandbox 'settings.json') -Algorithm SHA256).Hash
    $report = Invoke-LocalApi "$($initial.Url)/api/report?report=monthly_sales&location=local"
    $run = Invoke-LocalApi "$($initial.Url)/api/runs" 'POST' @{ report_id = 'monthly_sales'; month = '2026-10'; location = 'local'; revision = $report.revision }
    $secondId = ''
    if ($SecondArchive) {
        $next = (Resolve-Path -LiteralPath $SecondArchive).Path
        $active = @(Invoke-LocalApi "$($initial.Url)/api/runs") | Where-Object { $_.id -ceq $run.id } | Select-Object -First 1
        Assert-Delivery ($active.status -in @('QUEUED','RUNNING')) 'The report was not active when publication started.'
        Invoke-Maintainer @('publish', '--archive', $next, '--feed', $feed)
        $pointer = ConvertFrom-Json ([IO.File]::ReadAllText((Join-Path $feed 'current.json')))
        $secondId = $pointer.build_id
        Assert-Delivery ($secondId -cne $firstId) 'Use two separately built releases with different build IDs.'
        $checks.update_started_during_run = 'passed'
        $same = Open-TestWorkbench $sandbox
        Assert-Delivery ($same.Pid -eq $initial.Pid -and $same.BuildId -ceq $firstId) 'Publication changed the running application.'
        $checks.active_version_reused = 'passed'
    }
    $finished = Wait-TestRun $initial.Url $run.id
    Assert-Delivery ($finished.build_id -ceq $firstId) 'The run lost the application build identity.'
    $files = @(Invoke-LocalApi "$($initial.Url)/api/outputs?report=monthly_sales&month=2026-10&location=local")
    Assert-Delivery ($files.Count -eq 6) 'The report did not produce six workbooks.'
    $workbook = Join-Path $sandbox 'output\monthly_sales\2026-10\reports\monthly_sales.xlsx'
    $null = & $publisherPython -I -B -c 'import sys;from openpyxl import load_workbook;b=load_workbook(sys.argv[1],data_only=True);assert b.active.cell(b.active.max_row,2).value==1400;b.close()' $workbook
    if ($LASTEXITCODE -ne 0) { throw 'The generated workbook has the wrong total.' }
    $checks.report_execution = 'passed'
    Close-TestWorkbench $sandbox
    if ($SecondArchive) {
        $updated = Open-TestWorkbench $sandbox
        Assert-Delivery ($updated.BuildId -ceq $secondId) 'Reopening did not use current.json.'
        $checks.reopen_current = 'passed'
        Assert-Delivery ((Get-FileHash -LiteralPath (Join-Path $sandbox 'settings.json') -Algorithm SHA256).Hash -ceq $settingsHash) 'Updating replaced saved report preferences.'
        $checks.settings_preserved = 'passed'
        $updatedDraft = Invoke-LocalApi "$($updated.Url)/api/report?report=monthly_sales&location=local"
        $null = Invoke-LocalApi "$($updated.Url)/api/report?report=monthly_sales&location=local" 'PUT' $updatedDraft
        $definition = [IO.File]::ReadAllText((Join-Path $sandbox 'reports\monthly_sales\defs.yaml'))
        Assert-Delivery ($definition -match '(?m)^type:\s*my_project\.components\.report\.ReportComponent\s*$') 'Saving with the renamed app changed the rollback-compatible report type.'
        $checks.saved_report_compatible = 'passed'
        Close-TestWorkbench $sandbox
    }
    $movedFeed = "$feed-offline"
    [IO.Directory]::Move($feed, $movedFeed)
    $offline = Open-TestWorkbench $sandbox -Offline
    $expectedOffline = $firstId
    if ($SecondArchive) { $expectedOffline = $secondId }
    Assert-Delivery ($offline.BuildId -ceq $expectedOffline) 'Offline reopening did not use the last healthy cached release.'
    $checks.offline_cached_launcher = 'passed'
    Close-TestWorkbench $sandbox
    [IO.Directory]::Move($movedFeed, $feed)
    $movedFeed = ''
    if ($SecondArchive) {
        Invoke-Maintainer @('rollback', '--build-id', $firstId, '--feed', $feed)
        $rolledBack = Open-TestWorkbench $sandbox
        Assert-Delivery ($rolledBack.BuildId -ceq $firstId) 'Rollback did not select the retained release.'
        Assert-Delivery ((Get-FileHash -LiteralPath (Join-Path $sandbox 'settings.json') -Algorithm SHA256).Hash -ceq $settingsHash) 'Rollback replaced saved report preferences.'
        $checks.rollback_after_close = 'passed'
        $rollbackDraft = Invoke-LocalApi "$($rolledBack.Url)/api/report?report=monthly_sales&location=local"
        $rollbackRun = Invoke-LocalApi "$($rolledBack.Url)/api/runs" 'POST' @{ report_id = 'monthly_sales'; month = '2026-10'; location = 'local'; revision = $rollbackDraft.revision; asset_id = 'summary' }
        $rollbackFinished = Wait-TestRun $rolledBack.Url $rollbackRun.id
        Assert-Delivery ($rollbackFinished.build_id -ceq $firstId) 'The rollback run used the wrong release.'
        $checks.rollback_report_run = 'passed'
    }
    if ($NetworkTestRoot) { $checks.unc_feed = 'passed' }
    $result = [ordered]@{
        schema = 1; windows = [Environment]::OSVersion.VersionString
        powershell = $PSVersionTable.PSVersion.ToString(); timestamp = [DateTime]::UtcNow.ToString('o')
        first_build = $firstId; second_build = $secondId; checks = $checks
        desktop_shortcut_and_browser = 'manual_check_required'
    }
    [IO.File]::WriteAllText($Receipt, (ConvertTo-Json -InputObject $result -Depth 20), [Text.UTF8Encoding]::new($false))
    Write-Host "Delivery acceptance receipt: $Receipt"
    Write-Host 'Checks labelled not_run and the desktop/browser check remain unverified.'
} finally {
    foreach ($directory in @($sandbox, $otherSandbox)) {
        try { Close-TestWorkbench $directory } catch { Write-Warning $_.Exception.Message }
    }
    if ($movedFeed -and [IO.Directory]::Exists($movedFeed)) { Remove-Item -LiteralPath $movedFeed -Recurse -Force -ErrorAction SilentlyContinue }
    if ([IO.Directory]::Exists($feed)) { Remove-Item -LiteralPath $feed -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Module $module -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue
}
