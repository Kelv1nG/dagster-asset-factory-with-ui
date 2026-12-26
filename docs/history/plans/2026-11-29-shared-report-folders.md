# Shared and local report folders

Approved scope: configurable shared reports folder as the default; local reports
remain available. Save edits back to the opened location, display the destination,
offer a local copy, reject stale saves, and execute a local snapshot. Approval
portals, release packaging, and publication workflows remain deferred.

## Design

Persist shared-folder/default-location settings in the analyst's sandbox settings
file. Report identity in the catalog includes Local/Shared so equal report IDs
can coexist. Configuration, SQL, template, and graph layout belong to the selected
report folder; databases, generated files, snapshots, and history remain local.
Shared and Local runs with equal IDs have separate working/output subdirectories.

Return a content revision on load; require it on save. Serialize cooperating saves
with a filesystem lock and recheck the revision after validation. A conflict keeps
the user's draft available for reloading or saving as a local copy. Read-only
shared folders can still be browsed and run. An unavailable share leaves local
reports usable and displays an explicit warning.

Snapshot a report bundle into runs/<launch-id>/report before worker execution.
Preserve external input references; copy templates and dbt projects into the
snapshot. Record report location, source folder, and source revision with the run.

## Tasks

- [x] Backend tests for settings, duplicate IDs, copy isolation, stale saves,
      unavailable shares, local snapshots, and actual shared report execution.
- [x] Extract report-folder operations; extend workspace/API/CLI and worker paths.
- [x] Add Report folders dialog, location labels, explicit Save destination,
      save-copy destination selection, and conflict recovery actions in Svelte.
- [x] Rebuild and test the actual bundle, run regression checks and review.
- [x] Document configuration and Windows share verification limits.

## Review and verification

Independent review identified and corrected unnecessary writes for clean shared
runs, mixed snapshots during saves, absolute/home-reference path handling, and
installed dbt package preservation (including local package links). Readers use
existing save markers without creating files on read-only shares; copies detect
the first save starting mid-copy and remove their incomplete destination.

Focused regression tests cover these cases. Frontend tests rebuild the served
bundle and exercise shared/local selection, folder settings, conflict recovery,
and running unchanged shared reports without saving. Final verification:

- Full Python suite: 84 tests passed in 181.887 seconds.
- Frontend production rebuild and all four test files passed (20 scenarios).
- Ruff lint/format checks and ty passed.
- `dg check defs`: all component YAML validated and definitions loaded.

No installer, release updater, or approval portal was added. Windows UNC/SMB
behavior still requires checking on the target environment; tests here use Linux
temporary folders and actual Dagster/dbt/Excel execution.
