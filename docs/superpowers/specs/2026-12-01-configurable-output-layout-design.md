# Configurable report output layout

Date: 2026-12-01

Status: Approved for implementation by the user on 2026-12-01.

Design check: A fresh builder review found no important unanswered questions.

## Intent and agreed direction

Make generated files easy for analysts to find, grouped by report and reporting period. Ordinary use should require no path configuration; users who need a different arrangement can customize it.

The user chose a template with a useful default:

```text
Output root: <sandbox>/output
Folder template: {report}/{period}/{stage}

output/
  monthly_sales/
    2026-12/
      sources/
      inputs/
      processed/
      reports/
        monthly_sales.xlsx
```

`sources` holds fetched workbook copies, `inputs` holds extracted inspection workbooks, `processed` holds transformed inspection workbooks, and `reports` holds final rendered reports. The existing output filename setting continues to determine the final workbook filename.

Monthly and quarterly reports both use `YYYY-MM` as the period identifier. There is no monthly/quarterly folder category or frequency selector. For a quarterly report, `2026-12` identifies October through December 2026.

## Approaches considered

1. **Root plus editable template — selected.** A default works immediately, while a small set of placeholders supports different folder arrangements. This requires validation and a path preview.
2. **Root plus fixed layout presets.** Simpler to validate but restricts arrangements and requires more presets as needs grow. The user preferred customization through a template.

An explicit path for every report or stage is unnecessary setup for normal use and would make shared report definitions dependent on an analyst's machine.

## Proposed product behavior

These are implementation recommendations for approval, rather than additional requirements attributed to the user.

### Settings and preview

Extend the existing folder settings with two workspace settings:

- **Output folder:** defaults to `output` inside the current sandbox. An optional absolute folder overrides it.
- **Folder layout:** defaults to `{report}/{period}/{stage}`. Customization is optional, with a reset to the default.

Show a preview using the selected report and period, including the final report filename. For example, root `D:\AnalystOutputs` and layout `{period}/{report}/{stage}` preview as `D:\AnalystOutputs\2026-12\monthly_sales\reports\monthly_sales.xlsx`.

Store these preferences in the sandbox settings, alongside the existing report-folder preferences. Saving either group must preserve the other settings. Root and layout apply to all reports in that sandbox; per-report overrides are outside this increment. Shared report definitions do not contain another user's output-root preference.

Local and shared reports retain separate output namespaces: local reports use the chosen root; shared reports use its `shared` subfolder before applying the template. The preview includes this prefix. Path resolution must reject actual directory collisions between report/location/period/stage identities, including custom layouts, rather than silently sharing files.

Rename the UI's **Report month** label to **Report period**. Keep the `month` request field and existing `YYYY-MM` partition keys compatible.

### Template rules

Allow the placeholders `{report}`, `{period}`, and `{stage}`, each exactly once. Allow reordered placeholders and literal directory segments, for example `exports/{period}/{report}/{stage}`. Each placeholder occupies an entire directory segment. Stages remain the fixed names `sources`, `inputs`, `processed`, and `reports`.

Accept either slash style when editing and normalize it. Reject empty templates, unknown or repeated placeholders, absolute templates, drives, traversal, invalid Windows names, reserved device names, trailing dots/spaces, and paths exceeding the supported Windows runtime limits. Validate every resolved stage directory against its intended root, including junction/symlink redirects and collisions with sandbox definitions, execution state, working databases, and legacy output directories. Validation must also protect other reports' configured source files and templates from being overwritten.

The output root may be an absolute local path or a reachable UNC folder. Resolve the default relative to the sandbox, never the process's current directory. Preview and validation do not create the output folders; a run creates directories as needed. Invalid or unavailable destinations return a clear settings or launch error. Actual UNC acceptance remains pending until a test share is available, consistent with the existing packaging acceptance scope.

### Reporting period and data coverage

The period labels the report's output and working database. Folder naming does not determine the SQL's date filter. Keep the existing monthly `partition_start` and exclusive `partition_end` variables unchanged so current reports continue working.

A quarterly report's SQL must explicitly select its quarterly data. For `2026-12`, the required range is `[2026-10-01, 2027-01-01)`. Document a small monthly/quarterly SQL example using the existing date variables. Do not infer frequency from a report name, rewrite existing queries, or add a native quarterly partition definition in this change. The author must ensure the source data contains the required months.

### Runs, reruns, and cancellation

Resolve the settings into a concrete output policy before launching a run. Save that policy with the run and include it in the managed Dagster snapshot identity/descriptor, so a settings change reloads the code location with the correct policy even when the report revision is unchanged.

The API, native worker, output discovery, and download checks use one shared path resolver. Stop relying on the current `stage/month` glob or deriving a stage from its parent-directory position; retain report, location, period, asset, and stage as explicit metadata.

Block settings changes while a run is preparing, active, or has an unresolved submission outcome. Preserve current cancellation, recovery, ownership, and one-active-run behavior.

Working DuckDB databases remain at their existing sandbox `workspaces/.../<report>/<period>` paths. A selected-asset rerun continues to use that period's database and does not automatically materialize upstream assets.

For named sources, extraction should read the latest successfully fetched source copy for the same report, location, period, and source identity, even when a settings change placed that copy under an older output layout. A source-fetch rerun writes to the newly selected layout. Missing source copies still produce an actionable prerequisite error. Do not return to reading the original live workbook during extraction.

### Listing files and preserving old paths

Maintain a persisted artifact index recording produced workbook paths and their report, location, period, stage, asset, and originating run. Update it from completed file publications/materialization events, including successful assets before a later failure or cancellation; reconcile it after restart. A failed publication must not replace the previous valid artifact entry.

The normal period view shows the latest published artifact for each asset/output identity, even if different assets were last run under different layouts. Selecting a historical run can request artifacts associated with that run; expose an optional run filter without breaking existing report/month/location queries. Latest means publication order, not lexical path order. Older copies must not win simply because their directories sort first.

Use registered artifact identifiers for downloads from configurable roots; never accept an arbitrary absolute file path from the browser. Recheck confinement, redirects, workbook type, and existence when serving a registered artifact. An old configured root remains trusted only for its already registered artifacts, not for general browsing.

Existing `resources/<report>/<stage>/<period>` and `resources/shared/<report>/<stage>/<period>` files remain available through a compatibility adapter and existing `/files/...` links. They can be discovered without requiring a new run. New settings affect new publications; do not automatically move, rename, or delete existing files.

History records preserve output locations, not immutable workbook versions. Rerunning an asset to the same filename may replace its contents, as today. Missing or externally moved files are reported as unavailable rather than silently redirected to another file. Immutable archives are outside this increment.

## Boundaries and implementation constraints

- Build on the current Svelte UI, FastAPI routes, workspace service, and managed native Dagster runtime.
- Keep report definitions, original source workbooks, templates, working databases, and execution state protected from output-path collisions.
- Preserve existing run API compatibility and local/shared isolation.
- Keep the portable launch experience and default sandbox behavior; update build/smoke expectations for the new default output paths.
- Do not introduce scheduling, frequency detection, daily/yearly partitions, automatic data aggregation, file migration, or immutable run archives.
- Do not modify or restart the user's running app while preparing this design. Implementation remains in this chat after approval; no commits, publication, or release replacement are authorized by this design.

## Acceptance criteria

1. An unchanged setup generates files at `output/<report>/<YYYY-MM>/<stage>/...` and displays the final report's full path.
2. A custom root and reordered template produce exactly the previewed paths; UI links work for destinations outside the sandbox.
3. Invalid templates, redirects, output collisions, and protected-path overlaps fail before a run can write there.
4. A quarterly report labeled `2026-12` can use the documented SQL pattern for October–December, without changing monthly report behavior.
5. Existing outputs and links remain readable; no old workbook is moved or removed.
6. After changing layout, a selected extraction asset can reuse its last fetched source copy, and a SQL/report-only rerun can reuse its existing database. Neither rerun triggers unselected upstream assets.
7. Failed/canceled runs retain completed outputs, settings stay pinned per run, and restart reconciliation recovers output registrations.
8. Local/shared reports with the same name stay isolated. Period and historical-run views choose outputs by recorded identity/publication order rather than directory shape.
9. Default and custom-root paths are covered by meaningful resolver/API/native-rerun tests, frontend settings tests, and local portable smoke checks. UNC testing is recorded separately if no share is available.

## Left to the builder

Choose internal resolver/index types, atomic persistence details, artifact identifier encoding, settings field names, and the smallest accessible UI arrangement consistent with the behavior above. Specify these in the implementation plan. No new architecture, dependency, or execution-method choice is needed.
