# Workbench workplace component template

Give your workplace AI this handoff and the three starter files. The
template adds a Processing node that can depend on an upstream asset.

| Starter file | Place it in your workplace checkout |
| --- | --- |
| [workplace_step.py](workplace_step.py) | In the workplace Python package, for example `workplace_addon/workplace_step.py` |
| [workplace_adapter.py](workplace_adapter.py) | Alongside the Python step module |
| [workplace-node-settings.component.ts](workplace-node-settings.component.ts) | Under the manifest folder, for example `frontend/workplace-node-settings.component.ts` |

## Prompt for workplace AI

> Implement the Python adapter for our internal library. Identify its upstream
> inputs, settings, output, version, and runtime credentials. Keep private
> imports and API calls in the adapter. Use the same setting keys in the Python
> model, manifest, and Angular panel. Preserve the stable step type in reports.
> Test a single-node run and a full report with a library stand-in, then repeat
> with the internal dependency installed.

## Register the add-on

Save this example as `addons.json` in the workplace checkout. Adjust the module
path and settings to match the installed Python package.

```json
{
  "version": 1,
  "addons": [
    {
      "id": "workplace_step",
      "label": "Workplace step",
      "backend": "workplace_addon.workplace_step:WorkplaceStep",
      "revision": "1",
      "input_types": ["duckdb"],
      "output_types": [],
      "settings": [
        {
          "key": "operation",
          "label": "Operation",
          "kind": "text",
          "required": true,
          "default": "summarize"
        }
      ],
      "panel": {
        "entry": "./frontend/workplace-node-settings.component.ts",
        "export": "WorkplaceNodeSettingsComponent"
      }
    }
  ]
}
```

The manifest ID must match the step's literal Python `type`. Report definitions
store the type and settings, so keep the ID stable. Omit `panel` to use the
standard Angular form. It supports text, checkboxes, and selects. A select
specifies its choices as an `options` array. A custom panel receives `node`,
`invalidValues`, and `busy` inputs and emits a `fieldChange` output containing
`{ key, value }`.

This example consumes a database and has no downstream output. Match the
lists to the actual adapter. Read published inputs by dependency ID from
`workspace.inputs`. See the [typed node contract](../REPORTS.md#typed-sources-and-processing-nodes)
for file providers, processors and migration.

If the step writes a DuckDB table, declare `"output_types": ["duckdb"]`,
return `"artifact_type": "duckdb"` in the metadata and set `target_table` to its destination so
Workbench can check for collisions. To publish a preview in Assets, set
`"output": "processed_workbook"` on the add-on registration. Write the
completed workbook to `workspace.processed_dir / f"{asset_name}.xlsx"` using an
atomic replacement and return its path as `preview_path` in the run metadata.
Keep credentials in the workplace runtime.

## Run during development

For a sibling source checkout, [configure local add-ons](../REPORTS.md#local-add-ons)
once. Start `.\launch-ui.bat` and, for custom panels, run
`npm run dev --prefix frontend` in a second terminal after installing frontend
dependencies. Both use the same local manifest.

To test installed wheels instead, run these PowerShell commands from the core
checkout. In each terminal, set the manifest to the same absolute path.
Install the approved workplace wheels
in the Python environment used by Workbench, including any runtime dependencies.

```powershell
$env:WORKBENCH_ADDONS_CONFIG = 'C:\work\workbench-addons\addons.json'
uv pip install 'C:\work\workbench-addons\dist\workplace_addon-1.0.0-py3-none-any.whl'
uv run --no-sync python -m report_workbench.ui --workspace 'C:\work\workbench-sandbox' --no-browser
```

```powershell
$env:WORKBENCH_ADDONS_CONFIG = 'C:\work\workbench-addons\addons.json'
npm ci --prefix frontend
npm run dev --prefix frontend
```

Open the Angular dev server at `http://127.0.0.1:4200`. Edits to the external panel
appear in the running dev app. Restart the backend after editing Python. Restart
both services after changing the manifest. Bump `revision` when releasing a
new version of the private package so its registry can be distinguished from
the older build.

## Build a workplace Windows release

```powershell
.\tools\build_windows.ps1 -BuildId 'workplace-1.0.0' `
  -Output 'C:\work\workbench-addons\dist\releases' `
  -AddonsConfig 'C:\work\workbench-addons\addons.json' `
  -AddonWheel @('C:\work\workbench-addons\dist\workplace_addon-1.0.0-py3-none-any.whl')
```

Include any additional private runtime wheels in the same `-AddonWheel` array.
The release bundles the compiled panel and installs the wheels into its Python
runtime. The bundled manifest registers them at launch. The workplace checkout
owns the manifest, private source, dependency pins, and release artifact.

To build just the configured Angular UI, set `WORKBENCH_ADDONS_CONFIG` and
`WORKBENCH_ADDONS_STATIC_ROOT` to absolute paths, with the latter pointing to a
staging folder outside the core checkout. Run `npm run build --prefix frontend`.
To serve that build from the source backend, pass the staging folder as
`--static-root` and start with the same manifest.

## Acceptance checks at work

- Create, save, and reopen the node. Check that invalid settings show an error.
- Run the node alone and as part of a full report. Check the selected reporting
  period, upstream data, and expected output. Confirm a failed run preserves
  any previously published output.
- Open a report with a private node using plain Workbench. Its saved settings
  should remain visible. Running that node or dependent work should identify
  the missing add-on. A core report should still run.
