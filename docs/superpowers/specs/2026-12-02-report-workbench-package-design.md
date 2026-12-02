# Report Workbench package rename

## Intent

Replace the placeholder Python package `my_project` with `report_workbench` and the distribution name `report-workbench`. The app already presents itself to analysts as Report Workbench, so its visible name, local cache, sandbox, and release-feed formats stay the same.

## Behavior

- Source commands, imports, Dagster project registration, frontend build output, Windows launcher, packaging checks, and current docs use the new module name.
- Report definitions continue to write `my_project.components.report.ReportComponent` while old releases remain eligible for rollback. This is a persisted format identifier, not an application import. New code validates and loads that identifier through a compatibility alias.
- Existing local or shared `defs.yaml` files and immutable execution snapshots using that component path still load. The compatibility package also exposes the old UI and smoke entry points because already installed launchers invoke them. Application code imports only `report_workbench`.
- Existing published archives stay immutable. A future build produces a new release ID and is verified before publication. No release is published in this change.

## Checks

Test the new package imports and persisted report type, load an old report through Dagster, build and inspect the wheel including the compatibility paths, run the Python and frontend checks, and exercise the portable Windows build and local delivery workflow.
