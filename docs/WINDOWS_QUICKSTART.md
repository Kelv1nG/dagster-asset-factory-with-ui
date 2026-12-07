# Using Report Workbench

## Start it on your PC

1. Open the `dagster-asset-factory-with-ui` project folder.
2. Double-click **launch-ui.bat**.
3. Use the app in your browser. Keep the console window open.

To explore the API, add `/docs` to the app's address in your browser.

## Run or stop work

- **Run report** runs all steps for the chosen report period.
- Select a node and choose **Run this asset** to rerun just that step using its
  existing inputs. Changed settings are saved first.
- Choose **Cancel run** in Run activity to stop the active run. Wait for it to end
  before running again. Completed files stay saved.
  If a cancellation warning appears, use **Retry cancel**.

If a canceled or failed input blocks another asset, rerun that input first.
Rerunning SQL does not regenerate the final Excel file; run its report node afterward.

## Find your files

New runs save files inside your sandbox:

```text
output/<report>/<YYYY-MM>/
  sources/     Fetched workbook copies
  inputs/      Extracted tables
  processed/   Transformed tables
  reports/     Final Excel reports
```

Open **Report folders** to change the output folder or folder layout. The default
is `{report}/{period}/{stage}`; a preview shows the resulting report path.
Leave the output folder blank to use the sandbox default. Shared reports get an
extra `shared` folder. **Assets** shows full file paths and download links.

Existing files stay where they are and remain accessible. Rerunning to the same
filename replaces that file; run history does not archive older workbook versions.
Monthly and quarterly reports both use `YYYY-MM`: a quarterly `2026-12` report
covers October–December when its SQL selects that range.

## Stop it

Close the console window. Closing just the browser leaves the app running.

## Use the packaged version

Once a deployment folder is set up, double-click **Open Workbench.cmd** there.
After that, use the **Report Workbench** desktop shortcut.
The first installation verifies the bundled components and may take a few minutes.

When a new release is published, close the console and reopen that shortcut to
get the update. Your reports and settings stay saved.

## Create an update or roll back

Building and verification: [build instructions](PACKAGING.md#build-a-portable-runtime).
Publishing and rollback: [release instructions](PACKAGING.md#maintainer-publication-and-rollback).
