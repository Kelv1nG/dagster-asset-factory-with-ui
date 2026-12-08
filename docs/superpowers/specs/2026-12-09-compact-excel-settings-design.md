# Compact Excel Table Settings Design

## Intent
Make Excel table settings quicker to scan, keep configured headers visible when their section is open, and let Configuration use the height of a stretched workflow canvas.

## Behavior
- Put named Workbook source and Worksheet controls on one row when the inspector is wide enough. Keep direct Workbook path full width. Stack the controls if the inspector is too narrow.
- Tighten spacing only for Excel table settings. Keep Destination table visible. Put optional Column type overrides in a collapsed Advanced settings group with a summary of whether overrides are set; reveal invalid drafts.
- Keep How to extract collapsible. Its summary identifies the active method and, for a list, the number of selected headers. In Column headers mode, the editor grows to show its content and uses remaining space in a tall Configuration pane. A user may collapse the section manually.
- Let Configuration match the stretched canvas height on desktop instead of stopping at 650 px. A short canvas may still require Configuration scrolling. On narrow stacked layouts, use page height for Configuration.
- Preserve saved YAML, extraction behavior, draft validation, and other node inspectors.

## Approaches
- Chosen: keep the existing JSON field and disclosures, changing layout and sizing. This is a focused UI change and preserves templated header lists.
- Considered: separate per-column inputs. They could improve editing but would complicate templated expressions and change the editing workflow.
- Considered: shrink all form controls globally. This would affect unrelated node types and readability.
