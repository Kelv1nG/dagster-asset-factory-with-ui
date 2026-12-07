# Rename workflow assets

## Intent

An analyst can change the name of any existing Workbook, Excel table, SQL
model, or Excel report asset after creating it. The name shown on the canvas
and in the inspector is the asset identifier used by the saved report graph.

## Behavior

- The selected node offers **Rename** and opens a name dialog prefilled with its
  current name. Names follow the existing identifier rule: letters, numbers,
  and underscores, starting with a letter or underscore. Names are unique
  across visible nodes without regard to case. Cancel and unchanged submission
  leave the draft untouched.
- A Workbook rename updates references from Excel table steps. A processing
  step rename updates dependency references. The renamed node keeps its canvas
  position, selection, editor drafts, and SQL editor content.
- The Workbook source path and configured saved-copy filename, SQL `dbt_model`,
  destination table, and Excel report `output_filename` remain as configured.
  An older Workbook with implicit `<asset name>.xlsx` naming is pinned to that
  current filename when renamed.
- Renaming changes the asset's identity for future runs. Past run records and
  output receipts retain the former identity; a fresh run produces results for
  the new name. Renaming is unavailable during an active run.
- Saving uses the existing report save endpoint and backend validation. Report
  IDs and folders are outside this feature.

## Approaches

- **Selected:** Rekey the saved source or step in the frontend draft, update
  graph references and editor state, then save through the current endpoint.
  This gives a true asset rename and keeps the established backend contract.
- Add a separate display label while leaving the asset ID fixed. This would
  keep existing run identity but leave two competing names in configuration.
- Add a dedicated backend rename endpoint. This would duplicate the existing
  report save transaction without adding necessary behavior.
