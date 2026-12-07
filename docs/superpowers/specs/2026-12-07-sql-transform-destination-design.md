# SQL transform destination design

SQL transforms expose a visible, editable destination table in `schema.table` form. A new transform starts with `processed.<asset_name>`. The destination is independent of the asset name and dbt model name, so renaming an asset does not rename its table.

The destination is the DuckDB relation dbt actually materializes. For report-local projects managed by the workbench, each explicitly named model receives a dbt schema and alias. A selective schema macro returns the exact configured schema for those models and preserves dbt's normal schema behavior for other models. This supports two transforms with the same table name in different schemas and keeps `ref()` consistent across runs.

Existing steps without `target_table` keep their dbt-defined relation, including the sample project's `processed.regional_sales` alias. Custom dbt projects remain author controlled; an explicit destination must match the relation in dbt's manifest, or execution reports a clear mismatch. Before materialization, a read-only dbt parse checks the planned relation against the explicit destination, other declared outputs, and other SQL models in the report. The workbench must not silently overwrite a custom schema macro or existing model properties.

When Excel extraction would replace an existing table, it checks that table against the report's resolved dbt outputs first. Saving must preserve authored model properties when generated naming settings are retired, and reject competing model descriptions that cannot be reconciled safely.

Both parts of a destination must match `[A-Za-z_][A-Za-z0-9_]*`. A report rejects case-insensitive destination collisions across Excel extraction and SQL transform steps. Saving and copying a report must produce the same dbt configuration, and failed saves must not leave partial project changes.
