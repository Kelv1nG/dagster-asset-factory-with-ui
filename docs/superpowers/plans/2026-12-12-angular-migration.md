# Workbench Angular Migration Plan

> Use the [Workbench structure plan](2026-12-12-workbench-structure.md)
> alongside this migration for backend boundaries and the add-on registry.

> Use the Superpowers execution workflow for implementation. Complete and verify each task before moving on.

**Goal**

Move Workbench’s frontend to Angular using the workplace-approved JavaScript
toolchain. Preserve the existing report workflow and Windows release.

**Architecture**

Build a client-side Angular app on a separate branch and develop it beside the
current frontend. The Svelte app serves as the feature-parity baseline.
Implement new UI and add-on features in Angular using the existing FastAPI
endpoints, Dagster workers, and saved reports. At cutover, publish the Angular
browser assets with the existing offline Workbench package.

## Package approval

Use the workplace template as the migration baseline.

| Item | Workplace baseline |
| --- | --- |
| Angular | `^19.2.8` |
| Angular CLI | `^19.2.9` |
| Node.js | `20.x` at `20.11.1` or later |
| RxJS | `^7.8.2` |
| TypeScript | `5.7.3` in the migration lockfile. |

- Record the exact Node 20 version and use the workplace lockfile for the
  Angular build. The candidate was built with Node 20.20.2, Angular 19.2.25,
  Angular CLI 19.2.27, and RxJS 7.8.2. These patches are within the supplied
  version ranges. The migration lockfile still needs workplace approval, and
  the production dependency audit reports advisories on the Angular 19 line.
- Angular 19 and Node 20 have reached upstream end of support. Confirm whether
  the workplace baseline is also the intended target for the new release.
- Review the resolved dependency tree, including test and development tools.
  Angular’s application build uses esbuild, and its development server uses
  Vite internally. Include both in the package review. Use Angular components,
  forms, and the existing CSS and native SVG canvas before considering UI or
  graph libraries.
- Use the workplace `package-lock.json` for the full dependency review and
  verify installation with `npm ci` through the approved registry. Repeat the
  approval check when that lockfile changes.

[Angular version compatibility](https://angular.dev/reference/versions) ·
[Node.js release status](https://nodejs.org/en/about/previous-releases) ·
[Angular application build](https://angular.dev/tools/cli/build) ·
[Angular development tooling](https://angular.dev/tools/cli/build-system-migration#vite-as-a-development-server)

## Task 1. Establish the baseline and build the Angular shell

- [x] Run `npm test --prefix frontend` and record the current UI results. Use
  [the app tests](../../../frontend/tests/app.test.mjs) and the graph, panels,
  and theme tests as the behavior checklist for the port.
- [x] Create the Angular project under `frontend-angular/` on a migration
  branch, with its own package lockfile. Use Angular CLI’s application builder
  for a static browser build. Keep the existing frontend and release commands
  available until cutover. The Angular application now lives in `frontend/`.
- [x] Add a localhost dev proxy for `/api/**` and `/files/**`. Verify a
  read and a POST against the real FastAPI service, including its local-origin
  check. Save the Angular build in a separate directory during development.
- [x] Add an app shell that opens the existing report catalog and a report
  from FastAPI. Verify the same saved report format loads in Angular.

## Task 2. Prove the complete report workflow

- [x] Port the API client and report editor state to Angular. Keep the request
  and response shapes, report location and revision, and server error fields.
  Reuse the framework-independent graph and settings logic where it fits.
- [x] Render the existing workflow with native SVG and HTML. Edit a node,
  save it through FastAPI, reopen it, and verify the setting, graph, and layout
  persist. Start with the existing catalog, editor, run activity, and Assets
  views.
- [ ] Run one real report and one individual asset. Verify progress, enough
  log output to diagnose a failed step, final status, and the published
  workbook. Confirm Windows opens the generated workbook from its filename
  and that a delivered workbook opens from the registered network path when
  accessible. Check the separate Download action and reports-first sorting.
- [x] Verify the offline static Angular build can serve this complete flow
  through FastAPI before porting the remaining screens.

### Initial preview verification

The Svelte baseline passed all 99 tests. The Angular preview used Node 20.20.2
and a development lockfile pending workplace package review. In a disposable
workspace, the Angular browser saved a new filename and ran the October 2026
monthly sales report and its source asset through FastAPI. The workbook
download contained the expected total of 1400. The report appeared above its
upstream assets. The filename action sent the correct registered local path
to a stubbed Windows file opener. The compiled Angular app served by FastAPI
loaded the saved report. Live Excel and network-share opening, and the
packaged offline release, remain to be verified.

## Task 3. Reach feature parity

- [x] Port report creation and copying, local and shared locations,
  save conflicts, and folder and output settings. Check a saved legacy report
  can be opened, edited, saved, and rerun.
- [x] Port node creation, rename, removal, all editors, Excel extraction and boundary settings, SQL
  editing and destination checks, and report bindings and delivery settings.
  Preserve invalid drafts and inline validation.
- [x] Port graph connections, dragging, panel resizing, and theme preferences.
  Verify keyboard navigation and focus in dialogs, tabs, and controls.
- [x] Port batch submission and retry, cancellation, delivery retry, run
  history, and diagnostics. Verify failures and canceled runs remain visible
  across refreshes and that selecting an earlier run shows its files.
- [x] Run the Angular behavior tests plus the existing FastAPI and Dagster
  checks. Fix regressions before making Angular the default frontend.

## Task 4. Verify the Windows package and cut over

- [x] Switch the existing `frontend/` entry point and build scripts to the
  verified Angular app. Stage the emitted browser assets under
  `src/report_workbench/ui_static/`. Preserve the packaged offline Swagger
  assets, entry page, and any lazy-loaded JavaScript chunks. Update the
  [release builder](../../../tools/build_release.py) and wheel checks as needed.
- [x] Build the portable Windows candidate and run native acceptance for the
  full report, a selected asset, cancellation, and rerunning after cancellation.
- [x] Verify Workbench startup serves Angular and the bundled API docs.
  Reopen a saved workspace and check its workflows, history, and downloads.
  Use the previous Windows release as the rollback target.
- [ ] Run the candidate through the workplace deployment share. Verify
  delivery and Excel opening from a registered network path before rollout.

### Cutover verification

All 101 frontend tests and 40 FastAPI, launcher runtime, and report-library
tests passed. Workbench startup served Angular and the bundled API docs.
The October 2026 sample batch succeeded for both reports. Run history loaded
the workbook for the selected run after restarting Workbench.

The portable build 0.1.0-angular-candidate passed native Windows acceptance
for report execution, selected-asset execution, cancellation, and rerunning
after cancellation. The generated workbook contained the expected total of
1400. The archive checksum, frontend lockfile checksum, and browser assets
matched the release manifest.
All 11 Windows launcher checks passed, including real archive installation
and cache reuse.

The previous Windows release is the rollback target. Launch that release
with the same sandbox path if a rollback is needed. The Angular app uses
the existing report, workspace, and run history formats.

Workplace package approval and Excel opening from a live workplace share
remain rollout checks. The Angular workplace panel template is available
in the [handoff](../../workplace-component-template/HANDOFF.md).

## Task 5. Return to the workplace add-on plan

- [ ] Keep the external `addons.json` manifest, the stable step ID, and the
  Python registration design. Implement Angular settings forms and optional
  Angular components in the workplace build.
- [ ] Try one fake add-on from a sibling checkout. Verify settings appear with
  the add-on enabled, changes show in the development app, and the workplace
  build bundles the optional panel. Check that the core package works without
  the add-on installed.

See the [add-on configuration plan](2026-12-12-workbench-addons.md).
