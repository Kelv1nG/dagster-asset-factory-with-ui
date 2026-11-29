# Report-scoped configuration

The approved configuration shape declares one stable `report_id`, a mapping of
named `steps`, and local dependencies through `depends_on`. A report owns its
identity; individual steps configure ingestion, transformation, or rendering.

## Approaches

- Derive identity from the folder: removes the identifier entirely, but moving or
  renaming a report changes asset keys and workspace paths.
- Declare identity once in a report container: keeps identity stable across folder
  moves and supports a future UI supplying report context. This is the selected
  approach, with `depends_on` chosen during the discussion.

## Contract

- `defs.yaml` contains one `my_project.components.report.ReportComponent` with
  `attributes.report_id` and `attributes.steps`.
- Step keys are asset names. Each step has a short `type`: `excel_table`,
  `dbt_table`, or `excel_report`, its existing processing settings, and optional
  `depends_on: [local_step_name, ...]` (default empty).
- Steps do not declare `report_name`, `asset_name`, or `upstream_asset_keys`.
- The container validates report and step identifiers, nonempty steps, local
  dependency references, self-dependencies, and cycles before execution. Forward
  references and multiple upstream dependencies are supported.
- Duplicate step keys in file-backed YAML fail with a source location. Preserve
  Dagster template resolution in scalar and collection-valued step settings.
- Asset keys remain `[report_id, step_name]`, asset groups remain `report_id`, and
  all steps share the existing monthly partition definition and workspace policy.
- Paths resolve relative to the report configuration folder; absolute paths work.
- Existing `monthly_sales` asset keys, runtime paths, SQL parameters, and workbook
  output remain unchanged. Template `report_name` continues to receive the stable
  report ID from the runtime workspace.
- Renaming/moving a folder preserves identity; copying it as an additional report
  requires changing only its `report_id` for namespace isolation.
- Old standalone step YAML is replaced rather than supported as a parallel format.
  Existing step implementations become nested typed step models; direct execution
  receives the step name and base folder explicitly.
- Preserve comments, docstrings, type annotations, and processing/failure behavior.
- No new dependencies, UI, scheduler, or dbt functionality.

## Implementation decisions

`ReportComponent` assembles the asset definitions using the existing shared helper.
Typed step models use a discriminated union of derived input schemas, with required
literal type tags and Dagster's injectable settings. An explicit resolver selects
and resolves each nested step with its own source path and template scope. The container
binds each runner's step name and configuration base path without mutating models.
Python's standard-library graph utilities detect dependency cycles.

## Verification

Exercise real YAML loading, forward/multiple dependencies, malformed graphs,
configuration schema rejection, copied/moved reports, and isolated report IDs.
Retain the real Excel/dbt/DuckDB/rendering integration suite and run lint,
formatting, type checks, and Dagster definition validation.
