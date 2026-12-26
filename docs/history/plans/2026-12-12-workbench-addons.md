# Workbench Add-ons Implementation Plan

> Use the [Workbench structure plan](2026-12-12-workbench-structure.md)
> alongside the [Angular migration](2026-12-12-angular-migration.md).
> Build the add-on settings UI and custom panels in Angular.

> Use the Superpowers execution workflow for implementation. Work through these checks in order.

**Goal**

Register workplace processing nodes through one external config so Workbench core and private add-ons can develop independently.

**Architecture**

The workplace repo owns the manifest, Python package, and optional Angular
panel. FastAPI and its workers load the Python registration at launch. The
workplace Angular build uses the same manifest to register panel source during
development and bundle panels for a release. The config below defines the contract.

## Config contract

The workplace launcher and frontend build both accept `WORKBENCH_ADDONS_CONFIG`
as an absolute path to `addons.json`. If unset, Workbench starts with its
built-in node types. The workplace repo can commit the manifest and source
alongside its own dependency pins.

```json
{
  "version": 1,
  "addons": [
    {
      "id": "workplace_transform",
      "label": "Workplace transform",
      "backend": "workplace_addon.step:WorkplaceStep",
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

- `id` is the saved step's `type`. It is stable across add-on releases, unique
  ignoring case, and cannot reuse a built-in node type.
- `backend` selects an installed Python class with the same literal type ID,
  the existing Dagster step settings contract, and a
  `run(workspace, asset_name, base_path)` method. The Python model validates
  saved settings.
- `settings` controls fields and defaults for newly created nodes. Support text,
  checkbox, and select fields first. Select fields carry an ordered list of
  allowed values. Reserve `type` and `depends_on` for Workbench.
- `panel` is optional. Its `entry` resolves relative to the workplace manifest.
  Its named `export` identifies the standalone component compiled by the
  Angular build. Otherwise use an Angular form generated from `settings`.
  A custom panel receives the node, validation state, and busy state as inputs
  and emits field updates to the Workbench editor.
- A report saves its step ID, dependencies, and setting values. The external
  manifest supplies executable registrations. The browser gets public labels,
  field definitions, and panel availability.
- A missing add-on leaves its saved settings readable and editable for node
  removal. Report saves preserve those settings. A requested run that includes
  the missing node or requires its output fails with the add-on ID and a clear
  recovery message.

### Development and release

Run the backend and the Angular development app with the same manifest. Set
up the workplace panel as a watched source or linked library so edits appear
in the running development UI. Restart the relevant development service after
changing Python code or registration settings. Bind the backend to one
manifest version for the app session and give validation and Dagster workers
the same resolved path and content hash.

Workplace release builds bundle the configured panels and install the private
Python package in the same runtime as the workers. Build into a workplace-owned
staging directory and serve those assets through Workbench’s existing static-root
option. Bundle the current Swagger assets there as well. Keep the private build
output and dependency pins in the workplace release workflow.

## Implementation

### 1. Read and validate the registry

**Core files**

`src/report_workbench/addons.py`, `app_runtime.py`, and `ui.py`.

- [x] Add `tests/test_addons.py` with a fake installed package and a manifest
  outside the core checkout. Cover the default empty registry, duplicate and
  reserved IDs, an unavailable Python module, and a class whose literal step
  type differs from its manifest ID.
- [x] Implement a versioned loader that validates the complete config before
  registering the enabled classes. Include the offending ID in errors.
  Provide a public descriptor with only the fields the UI needs.
- [x] Resolve the config before starting the workers. Pass the resolved path
  and content hash through `runtime_environment()`. Test that a relative
  working directory change has no effect and an edited manifest is reported
  before a worker can execute a different configuration.
- [x] Run `uv run python -m unittest tests.test_addons tests.test_app_runtime -v`.

### 2. Connect the registry to report execution

**Core files**

`src/report_workbench/components/report.py`, `report_library.py`,
`workspace.py`, `report_workspace.py`, and the Dagster snapshot and
execution modules.

- [x] Add a test report using an Excel import, a fake registered step, and a
  render step. Test definition loading, saving, copying a report, snapshotting,
  and running both the full report and the add-on asset. Verify the worker
  receives the selected month and uses the existing dependency order.
- [x] Build the typed step resolver from the built-ins and registry. Keep
  Dagster’s existing per-field resolution and the normal asset wrapper. Apply
  the existing destination checks to add-on steps declaring a table, and the
  existing publication and recovery contracts to any managed workbook preview.
- [x] Test removal by reopening the saved report with the registry unset.
  Verify normal reports still run, the unavailable step retains its settings,
  and selecting that step or dependent work gives the expected error.
- [x] Run `uv run python -m unittest tests.test_addons tests.test_report_component tests.test_dagster_execution -v`.

### 3. Register the UI and support live development

**Core files**

The Angular build configuration and its workflow menu, settings editor, and
Assets components.

- [x] Add frontend cases for the default Add menu, adding a schema-driven
  node, field validation and persistence, a configured custom panel, and an
  unavailable saved node. Cover the Assets view when an add-on publishes a
  preview and when it has no file.
- [x] Return public add-on descriptors from `GET /api/workspace`. Use the ID to
  populate the Add menu, label nodes, apply defaults, and select the settings
  panel. Provide the standard form when no custom panel is configured.
- [x] Generate compile-time Angular imports for configured custom panels.
  Resolve each entry under its configured workplace source root. Verify live
  reload by editing a panel in a sibling checkout. Report a frontend/backend
  config mismatch and keep mismatched panels unavailable.
- [x] Run the Angular test target and test live reload in the browser.

### 4. Verify workplace packaging and update the handoff

**Core files**

`tools/build_release.py`, `src/report_workbench/ui.py`, and the
[workplace component handoff](../../workplace-component-template/HANDOFF.md).

- [x] Add a build check that uses a fake private Python wheel and Angular panel
  outside the core checkout. Verify the workplace bundle goes to its staging
  directory and a plain core build excludes both the fake add-on and its assets.
- [x] Wire the staged UI into the existing packaged boot path. Verify an internal
  release starts, renders its panel, and runs its add-on from the installed
  worker runtime. Verify the core checkout has no private build products.
- [x] Replace the handoff’s manual-registration instructions with an external
  manifest example and the verified development and release commands.
