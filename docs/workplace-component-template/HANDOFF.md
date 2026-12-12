# Workbench workplace component template

Give your workplace AI this file and the three starter files alongside it.
Fill in the private API, settings, and output format inside your workplace
environment. This template assumes a **Processing** node with an optional
upstream dependency. Change that assumption if the library fetches source data
or produces the final report.

| Starter file | Purpose | Destination in a workplace Workbench checkout |
| --- | --- | --- |
| [workplace_step.py](workplace_step.py) | Validates node settings and delegates execution | `workplace-owned Python package` |
| [workplace_adapter.py](workplace_adapter.py) | Calls the private library and translates its result | `workplace-owned Python package` |
| [workplace-node-settings.component.ts](workplace-node-settings.component.ts) | Edits the node’s settings and emits changes | Workplace-owned Angular source |

The adapter starts with an explicit error until it has a real implementation.
Use a temporary stand-in for the library during tests.

## Prompt for workplace AI

> Implement this optional Workbench workflow node in the workplace checkout.
> Inspect the internal library and fill in the five fields below. Keep the
> private import and API calls inside the adapter. Keep the Angular settings
> panel separate and use the existing Workbench report save and run APIs.
> Ship the adapter, node settings, private dependency, and registration
> changes together as an optional workplace build. Test the build with the
> extension installed and with it omitted.

| Fill in at work | What to specify |
| --- | --- |
| Purpose | What does the library do, and what should the canvas label say? |
| Input | Which upstream assets, files, tables, or selected reporting period does it need? |
| Settings | Which non-secret values does the analyst choose, and which values are required? |
| Output | Does it return a DuckDB table, publish a workbook, or only record run metadata? |
| Runtime | What internal package version, authentication mechanism, and workspace access does the worker need? |

## Wire it into the workplace build

Keep the three starter files in the workplace repository or build overlay.
Give the Python package a stable step type and keep the private library
import in the adapter. Put the Angular panel next to the workplace
manifest and give it a named standalone component export.

The [add-on registry plan](../superpowers/plans/2026-12-12-workbench-addons.md)
defines how the launcher and Angular build will discover these files through
the external manifest. The starter files define the pieces to hand off
while registration is being built. Use the same field names in the Python
model, manifest, and Angular panel.

If the step writes a table, include its destination in the existing table
collision checks. If it publishes a workbook, use the Workbench publication
metadata so the Assets view can associate the file with the step.

The validation subprocess and Dagster worker need the same private Python
package and runtime credentials.

## Example settings

```yaml
steps:
  internal_transform:
    type: workplace_step
    depends_on: [raw]
    operation: replace_me
```

This assumes the same report already contains a step named `raw`.

## Acceptance checks inside work

- Create, save, and reopen the node. Verify that its settings round-trip and
  invalid settings show an actionable error.
- Run the node alone and as part of a full report using a library stand-in.
  Verify the selected period, upstream data, and expected output. Check that a
  failed run preserves any previously published output.
- Run a normal report with the extension omitted. Open a report with a saved
  private node and verify that its settings are preserved and any dependent
  run explains how to restore the extension.
