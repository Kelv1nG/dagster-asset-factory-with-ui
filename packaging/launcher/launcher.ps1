#requires -version 5.1
param(
    [string]$FeedRoot = '', [string]$Workspace = '', [string]$CacheRoot = '',
    [switch]$UseCached, [switch]$NoBrowser, [switch]$NoShortcut, [switch]$NonInteractive,
    [ValidateSet('Main','ReadFeed','CopyArchive')][string]$Operation = 'Main',
    [string]$ResultPath = '', [string]$Source = '', [string]$Destination = '', [string]$ProgressPath = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
    Import-Module (Join-Path $PSScriptRoot 'Workbench.psm1') -Force
    switch ($Operation) {
        'ReadFeed' { Read-WorkbenchFeedDocument $FeedRoot $ResultPath }
        'CopyArchive' { Copy-WorkbenchArchive $Source $Destination $ProgressPath }
        'Main' {
            $null = Start-Workbench -FeedRoot $FeedRoot -Workspace $Workspace -CacheRoot $CacheRoot `
                -UseCached:$UseCached -NoBrowser:$NoBrowser -NoShortcut:$NoShortcut -NonInteractive:$NonInteractive
        }
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
