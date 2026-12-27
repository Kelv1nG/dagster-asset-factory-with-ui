# Windows application packaging

For everyday launch and release commands, see the [Windows quick start](WINDOWS_QUICKSTART.md).

The portable builder, Windows launcher/cache, and maintainer release commands are
implemented and have passed local automated acceptance on Windows x64. UNC/SMB
and manual desktop/browser acceptance remain required before analyst delivery.
The existing source-development launcher remains available.

## Analyst launch and updates

Open `Open Workbench.cmd` from the deployment share once. It caches the bootstrap
locally and creates a **Report Workbench** desktop shortcut. Later launches use
that shortcut, read `current.json`, and copy a missing release into a new local
cache directory before opening the app. Analysts need built-in Windows PowerShell
5.1 allowed by their organization and their normal browser. Python, uv, npm,
Node.js, and the source repositories are bundled or used only by the builder.
The launcher does not change execution policy.

On first installation, the launcher verifies the archive's size and SHA-256,
extracts it, and checks imports using its bundled interpreter. Full before/after
runtime checksum scans and report-output assertions run during build acceptance;
the import-only installation probe does not repeat those full scans or issue a
full acceptance receipt.

An open sandbox keeps running its selected build. Reopening it opens the same UI.
Close the application console and launch again to use a newly published release;
closing only the browser leaves the application running. Generated data and report
preferences stay in the sandbox across app updates and rollback.

If a share read, download, or verification fails, the launcher offers the last
successfully started cached release. First launch requires access to the share.
You can also explicitly reopen offline:

```powershell
& "$env:LOCALAPPDATA\ReportWorkbench\Launcher\Open Workbench.cmd" -UseCached
```

Per-user local files live under `%LOCALAPPDATA%\ReportWorkbench`:

```text
Launcher\                   # Bootstrap and local entry point
Cache\<archive-key>\        # Immutable extracted releases
Downloads\                 # New transfers and short staging folders
Logs\                      # Unexpected startup diagnostics
Sandbox\                   # Default reports, snapshots, databases, and outputs
bootstrap.json              # Feed, selected sandbox, last healthy build
```

Cache directory names use 16 checksum characters to keep PowerShell 5.1 paths
short; the complete checksum and logical build ID are checked in metadata. Existing
cached releases are never overwritten or automatically deleted. `-Workspace` can
point to an existing local sandbox. `-CacheRoot` can choose a shorter local cache
path if required by Windows path limits; the sandbox must be outside its Cache,
Downloads, and Launcher folders. Source development CLI defaults are unchanged.

## Build a portable runtime

Use a Windows x64 build machine with Python 3.12, uv, and the Node/npm version
specified in `frontend/package.json`. Keep both Excel-library repositories at
the relative locations in `pyproject.toml`. These are builder prerequisites;
analysts will use the resulting bundled runtime.

For example, keep the build inputs together like this:

```text
C:\Work\repositories\
  dagster-asset-factory-with-ui\
  excel-data-reader\
  excel-template-writer\
```

Use an `excel-data-reader` checkout with `ExcelReader.find_values_from_anchor`,
`header=` on both marker methods and
`TableQuery(column_pattern=...)` with `Capture` and `SkipBlank`. Some checkouts
share the same `0.6.0` version across these API changes. The relocated runtime
smoke check verifies these capabilities. To check the reader installed in the
build environment, run the probe from the repository root.

```powershell
uv run --no-sync python -c "from excel_data_reader import BodyPolicy, Capture, ExcelReader, SkipBlank, TableQuery; assert callable(ExcelReader.find_values_from_anchor); assert BodyPolicy.stop_at('END', header='column1').marker_header == 'column1'; assert BodyPolicy.stop_before('END', header='column1').marker_header == 'column1'; TableQuery(column_pattern=(Capture('id'), SkipBlank(), 'column1'))"
```

If the probe fails, check that the sibling checkout has both capabilities.
Then refresh the installed reader with
`uv sync --locked --reinstall-package excel-data-reader` and rerun the probe.

From the repository root in PowerShell:

```powershell
.\tools\build_windows.ps1 -BuildId "0.1.0-20261129.1"
```

The build installs locked production dependencies and the app/Excel-library
wheels into the pinned standalone interpreter in `packaging/runtime.json`.
It builds/tests the frontend, verifies required package data, removes console
entry points containing build-machine paths, and records wheel/lock/runtime
hashes and third-party notices.

Source-only registry dependencies are fetched with their `uv.lock` checksums and
built into wheels on the builder, then installed alongside the application wheels.
The locked dbt parser uses this route to fetch its Windows wheel at build time.
The release records both the source archive and resulting wheel hashes; analysts
do not execute package build hooks or download parser binaries.

The runtime is moved to a different folder containing spaces before its own
interpreter runs the acceptance check. That check imports the native dependencies,
starts the private Dagster service, executes real dbt through GraphQL, verifies nine
workbook outputs under `output/monthly_sales/2026-10/<stage>` and the October total
of 1400, reruns only the SQL summary asset,
cancels a running dbt query, and reruns after cancellation. It also checks that the
runtime was not changed. Full acceptance requires a fresh sandbox; import-only
launcher checks do not start services or edit reports.
The first installation allows up to five minutes for cold native imports. Cached
launches skip that installation probe; application readiness has its own 90-second
limit. A freshly extracted runtime took 147.672 seconds for the import probe on
this development PC; this is separate from service startup and report execution.
Only then does the builder create:

```text
dist/releases/<build-id>/
  workbench-win-x64.zip
  manifest.json
  release.json
  acceptance.json
```

The ZIP root contains `python/python.exe`, installed packages, `release.json`,
and `THIRD-PARTY-NOTICES.txt`. Reusing an output build ID is refused. Failed
builds do not emit a verified release archive; choose a new ID when retrying.
Building does not publish or change a deployment share.

Build staging uses a short temporary directory rather than nesting the runtime
under the output build ID. If your temporary directory is unusually deep, pass
`-StagingRoot "C:\WorkbenchBuild"` with a short writable local directory.

For a previously downloaded Python archive:

```powershell
.\tools\build_windows.ps1 -BuildId "0.1.0-20261129.2" -RuntimeArchive "C:\Downloads\python-runtime.tar.gz"
```

Its SHA-256 must still match the pinned archive. The pin's source link points to
the publisher's immutable release asset list; changing the pin requires another
native relocation acceptance run.

To independently repeat acceptance after extracting the ZIP to another folder:

```powershell
.\tools\smoke_windows.ps1 -ReleaseRoot "C:\Workbench Acceptance\release"
```

This invokes only the extracted runtime. By default it creates a fresh temporary
sandbox and JSON receipt outside the release and prints the receipt's path.
Use a fresh sandbox for acceptance, not an analyst's existing report data.

## Maintainer publication and rollback

Initialize a deployment directory separately from report configuration storage.
Install the stable bootstrap before publishing the first release:

```powershell
uv run python -m report_workbench.releases init --feed "\\server\ReportWorkbench" --shared-reports "\\server\TeamReports"
```

Initialization is idempotent when files/defaults match. It refuses to replace an
existing different bootstrap or deployment default. Application publication does
not change these bootstrap files. Initial shared-folder defaults are applied to a
new sandbox; an analyst's existing `settings.json` wins.
The bootstrap runs `report_workbench.packaging_smoke` and `report_workbench.ui`.
Refresh older launchers before rollout. Publishing an application ZIP leaves
the bootstrap in place. Follow the [migration handoff](WORKBENCH-MIGRATION.md)
when updating an existing feed or planning a rollback.
The defaults schema is illustrated in
[`packaging/deployment.example.json`](../packaging/deployment.example.json).

Publishing copies a completed, accepted archive under its unique build ID, verifies
the destination checksum, and updates `current.json` last. Existing archives and
bootstrap scripts are not replaced. Publication and rollback use the same
exclusive operating-system file lock.

```powershell
uv run python -m report_workbench.releases publish --archive ".\dist\releases\0.1.0-20261129.1\workbench-win-x64.zip" --feed "\\server\ReportWorkbench"
uv run python -m report_workbench.releases rollback --build-id "0.1.0-20261129.1" --feed "\\server\ReportWorkbench"
```

Rollback verifies a retained archive and its receipt before changing the pointer.
It does not restore sandbox contents or report edits. A completed upload whose
pointer update failed remains available for an explicit rollback/select operation;
incomplete transfers are removed. The old pointer remains intact after failures.

## Verification status

Linux checks exercise real app/library wheel builds and isolated imports, archive
validation, required UI/example assets, and real dbt execution without a `dbt`
executable on PATH. The build command intentionally requires Windows x64 and
cannot turn a Linux test run into Windows acceptance evidence.

Before rollout, verify a standard-user Windows run without installed development
tools or internet, then UNC publication/launch, offline reopening, duplicate
launches, concurrent old/new releases, and rollback using the completed bootstrap.
See the original [packaging design](history/specs/2026-11-29-windows-packaging-design.md)
and [verification ledger](history/plans/2026-11-29-windows-packaging-progress.md)
for historical results. Use the checks below for the current release.

Run the authored Windows checks from built-in Windows PowerShell:

```powershell
.\packaging\tests\launcher.tests.ps1 -ReleaseArchive ".\dist\releases\<first-build>\workbench-win-x64.zip"
.\packaging\tests\delivery.tests.ps1 -FirstArchive ".\dist\releases\<first-build>\workbench-win-x64.zip" -SecondArchive ".\dist\releases\<second-build>\workbench-win-x64.zip"
```

Use two separately built archives with different build IDs. The delivery test
creates unique temporary sandboxes and a test feed, runs a real report, publishes
while the old application is open, tests duplicate launches and independent ports,
reopens into the new version, checks saved preferences, opens offline using the
cached launcher, and rolls back. It writes a JSON receipt and cleans up its owned
processes and temporary data. `-NetworkTestRoot "\\server\WritableTestShare"`
repeats these operations in a unique UNC test subfolder; it does not use the live
deployment folder. Missing second-archive/UNC cases are labelled `not_run`.
Desktop-shortcut creation and default-browser opening need a manual check.

On November 29, 2026, native builds `0.1.0-20261129.4` and `0.1.0-20261129.5`
passed relocated runtime/report acceptance on Windows 11 x64 with Python 3.12.16.
All 125 Python tests, 21 frontend tests, and 11 launcher checks passed. The local
two-release delivery run passed all 10 applicable checks under Windows PowerShell
5.1. Its receipt is `dist/releases/0.1.0-20261129.5/delivery-acceptance.json`.

An earlier delivery attempt returned an HTTP 500 during the report workflow;
the diagnostic rerun passed. This transient failure is recorded in the execution
ledger and is not claimed as a separately diagnosed/fixed application bug.
UNC/SMB, manual desktop/browser checks, and a target analyst environment without
development tools or internet remain unverified. Python/frontend tests do not
substitute for those checks; the package is not yet cleared for analyst rollout.

On December 1, 2026, the native Dagster integration passed 186 Python tests,
28 frontend tests, 11 launcher checks, and all 10 applicable local delivery checks.
Build `0.1.0-20261201.6` passed relocated full-report, single-asset, cancellation
and rerun acceptance, verified six workbooks and total 1400, retained run build
identity and left the runtime unchanged. Its ZIP is 230,201,743 bytes (219.54 MiB).
Native and delivery receipts are beside that archive under `dist/releases/`.
See the [integration verification record](history/plans/2026-12-01-ui-fastapi-dagster-api-progress.md)
for timings, decisions and the remaining rollout checks.

## API imports

For public APIs, leave `api_authenticator.py` absent. Workbench sends no API
credentials and skips Requests' automatic lookup of saved netrc credentials.

For authenticated imports from a checkout, copy
[`api_authenticator.py.example`](../api_authenticator.py.example) to
**`api_authenticator.py`** beside `pyproject.toml` and `launch-ui.bat`.
Git ignores the private copy. Pulling changes leaves your local setup in place.
If you used the earlier location, move your declaration to this file.
Workbench no longer looks for the old filename in Local AppData.

For a cached Windows installation, put the same file beside the local
`Launcher\Open Workbench.cmd`. Keep it out of the shared feed and report
folders. Workbench executes the file with the worker's permissions, so
allow only trusted users to edit it.

Use the object you would already pass as Requests' `auth=`.

```python
from company_auth import CompanyAuth

AUTH = CompanyAuth()
```

Replace the example import with your existing library. It must be importable
in the worker's Python environment, including an isolated Windows build.
Use runtime credentials and avoid logging secrets. The file supplies no URL.
Workbench checks whether the file is present when the run starts. Adding,
removing or editing it during a run requires a new run. An unreadable or
invalid file stops the import before the request.
An updated external library or credential change may require a restart and
a fresh import. When installed, the authenticator applies to every API
node, including nodes in shared reports. Review those URLs before
running reports from others. Workbench ignores any previous host approvals.
