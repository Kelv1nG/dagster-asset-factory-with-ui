# Report Workbench migration handoff

The application now ships only the `report_workbench` Python package. Plan the
report and Windows launcher updates together. Older launchers cannot start this
release, and Dagster cannot import the former component path.

This guide covers the Python package rename. For reports with manual SQL
bindings, also follow the [table binding migration](TABLE-BINDING-MIGRATION.md)
before running a report in the updated application.

## Report owners

1. Wait for runs to finish, close Workbench, and back up the affected report
   folders. Coordinate the change with anyone using the same shared folder.
2. Check each local sandbox's `reports/<report_id>/defs.yaml` and each shared
   report folder, including copies of the bundled examples. Replace the top-level
   `type: my_project.components.report.ReportComponent` line with

   ```yaml
   type: report_workbench.components.report.ReportComponent
   ```

   This rename alone leaves `attributes` and `settings.json` unchanged. New reports and saves already use the new path.
3. Leave `execution/active.json`, `execution/snapshots/` and `runs/` intact.
   Workbench starts without loading the previous report. On the next run it
   builds a new snapshot for the current component format. Use the original
   release if you need to load an old snapshot directly.
4. Review the [configuration version](REPORTS.md#configuration-versions).
   After updating the settings, add `schema_version: "0.1"` under `attributes`
   in `defs.yaml`. Refresh the library and verify the report is ready. Run a
   known test period in a separate sandbox and check the generated workbook.

## Windows deployment and scripts

- Update Python imports and `python -m` commands to use
  `report_workbench.components.report`, `report_workbench.ui`, and
  `report_workbench.packaging_smoke`. Source checkouts can use `uv sync --locked`
  and the existing `launch-ui.bat`.
- Back up the deployment bootstrap and each user's cached launcher. Install the
  matching `Workbench.psm1`, `launcher.ps1`, and `Open Workbench.cmd` from
  `packaging/launcher/` in the deployment folder. Keep `deployment.json` and
  existing releases. Publishing a ZIP leaves these scripts unchanged, and
  `releases init` refuses to overwrite a different bootstrap.
- With the app closed, move the old cached `Launcher` folder to a backup.
  The default location is `%LOCALAPPDATA%\ReportWorkbench\Launcher`. Open
  `Open Workbench.cmd` from the updated deployment using the same sandbox and
  cache root to recreate the cached launcher. Verify online and offline launch.
- The [delivery test](PACKAGING.md#maintainer-publication-and-rollback) expects
  both archives to support the Workbench module paths. Its JSON receipt now
  reports `saved_report_type` in place of `saved_report_compatible`.

## Rollback

Changing the release pointer alone does not restore report files or launcher
scripts. If the target release requires the old package, restore its matching
bootstrap, cached launcher, and backed-up definitions together. Preserve any
newer edits before restoring backups.
