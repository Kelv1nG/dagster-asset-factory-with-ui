# Excel Extraction Settings Groups

## Intent

The Excel table inspector is a flat list today. Additional `excel-data-reader`
options would make it hard to scan. Group the two extraction concerns already
present, while keeping the remaining fields and saved report format unchanged.

## Approaches

- **Collapsible sections (chosen):** keep the inspector in one place and let a
  user reveal the extraction controls they need. This leaves room for later
  reader options without adding navigation.
- **Separate tabs:** each group has room, but switching tabs hides context while
  editing a single table.
- **Always visible headings:** easy to implement, but the panel still grows as
  more reader options arrive.

## Design

For `excel_table` nodes only, place the existing `columns` or `table_name`
field inside a native, keyboard-accessible **How to extract** disclosure. Its
summary says **Column headers** or **Excel Table**. It starts open. Add an
editor-only selector inside the group to switch between these modes. A new
report still starts with `table_name: Table1`; choosing Column headers replaces
that selector with an empty `columns` list for the user to fill in. Switching
back removes `columns` and marker settings so the native-table configuration
remains valid. Preserve both modes' in-progress values while the same report
draft is open, but serialize only the active mode.

For header-selected nodes, place the existing **Stop body** selector and its
conditional marker text and selected-column controls in a separate **Body
rules** disclosure. Its summary shows the current rule: **After two blank
rows**, **Stop before marker**, or **Stop at marker**. It starts closed for the
default rule and open for an active marker, so configured boundaries remain
visible. Native Excel Table nodes continue to hide marker controls because
their authored bounds apply.

Keep workbook source/path, worksheet, destination table, and column type
override fields in their current order outside these disclosures. Keep the
existing `stop_at`, `stop_before`, and `marker_header` keys and validation.
The grouping is editor presentation only; report YAML, API payloads, Dagster
behavior, and reader queries do not change.

The group summaries and open state must reflect the selected node. Switching
nodes must not show another node's open state. Editing fields inside a group
must retain existing draft validation and Save behavior. Tests will cover
field placement, default and active group state, native mode, switching a new
report's starter to headers, and existing marker editing. Rebuild the
checked-in UI bundle from frontend source.
