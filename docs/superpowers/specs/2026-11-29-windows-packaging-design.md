# Windows packaging and updates

Status: source implementation and local native Windows automation are complete.
UNC/SMB, manual desktop/browser, and target analyst-environment acceptance remain
required before rollout; see the execution ledger.

## Intent

Analysts open one familiar shortcut, get the current application on reopening,
and run reports in their own sandbox. Publishing an update must work while an
older version is open. Analysts do not choose versioned executables or install
Python, uv, Node.js, npm, or the source repositories.

Existing requirements: Windows, shared configurations with local overrides,
local working databases and outputs, no background scheduler, and continued
use of the custom browser UI. Application updates and shared report edits have
separate lifecycles. The approval portal remains deferred.

## Approaches

1. **Portable Python application, copied locally by a stable launcher:** matches
   the earlier agreed update model and preserves normal Python worker processes.
   Larger downloads, but dependencies can be inspected and tested normally.
2. **Frozen executable:** could offer a native executable, but requires additional
   handling for Dagster discovery, worker module execution, native libraries,
   and dbt invocation. It still needs the same versioned update scheme.
3. **Install dependencies on analyst machines:** a smaller distribution, with
   first-launch installation and environment differences to support.

The plan recommends option 1. The stable launcher/local-cache architecture was
agreed earlier; using a portable CPython distribution is an implementation
recommendation, not a newly confirmed user preference.

## Planning assumptions

- First target: Windows x64, standard user account, local default browser.
- Network share access uses the analyst's existing Windows identity.
- Built-in Windows PowerShell 5.1 is allowed by the organization's script policy.
  The launcher does not change execution policy. If scripts are blocked, a
  policy-approved launcher must be arranged before rollout.
- Windows release builds and acceptance tests run on a Windows x64 machine or
  runner. Linux checks cannot establish Windows native-library compatibility.
- Build-time downloads are permitted; analyst launch and execution need no
  internet or package-manager access.

## Physical layout

Deployment share, chosen by the application maintainer:

```text
\\server\ReportWorkbench\
  Open Workbench.cmd
  launcher.ps1
  deployment.json
  current.json
  releases\<build-id>\workbench-win-x64.zip
```

Per-user local storage:

```text
%LOCALAPPDATA%\ReportWorkbench\
  Launcher\                     # Cached bootstrap + local offline shortcut
  Cache\<archive-key>\          # Completed release, keyed by checksum prefix
  Downloads\                    # Partial transfers and staging
  bootstrap.json                # Feed location and last successfully started build
  Logs\
  Sandbox\                     # Existing workspace layout, outside Cache
```

The archive contains `python/python.exe`, its standard library and installed
production packages, `release.json`, and third-party notices. The installed
`my_project` package includes the compiled Svelte assets and example report
files. No editable installs, repository-relative dependencies, copied virtual
environment, or build-machine entry-point paths may be required.

Choose an exact CPython 3.12 patch/distribution archive and SHA-256 during the
Windows build spike; record them in build configuration. A standalone runtime is
recommended because uv's CPython distributions are designed to be self-contained
and portable. Native dependencies still require a real relocation test.
[uv managed distributions](https://docs.astral.sh/uv/concepts/python-versions/#managed-python-distributions),
[standalone archive layout](https://gregoryszorc.com/docs/python-build-standalone/main/distributions.html).

## Release identity and publication

Every build has a unique, never-reused ID, such as `0.1.0-20261129.1`. Record the
source revision when available, dependency lock hash, runtime identity, frontend
build hash, and local-library wheel hashes in `release.json`. IDs label builds;
the launcher never sorts them to guess which one is latest.

`current.json` is the only pointer to the current release:

```json
{
  "schema": 1,
  "build_id": "0.1.0-20261129.1",
  "platform": "win-x64",
  "archive": "releases/0.1.0-20261129.1/workbench-win-x64.zip",
  "sha256": "<archive SHA-256>",
  "size_bytes": 123456789
}
```

Only a completed, verified release can be published. Upload into a new build
directory; verify the destination's hash; replace `current.json` last using a
temporary file on the same share. Refuse an existing build ID. Publishing changes
neither an existing release nor the bootstrap scripts. Concurrent publishers are
serialized with an exclusive file handle; do not replace a pointer in place by
truncating it. Verify actual replacement behavior on the target SMB share.

Rollback republishes the pointer to a retained, previously validated build. It
does not edit analyst data or undo report configuration changes. This first
release does not introduce a sandbox schema migration; any later incompatible
change needs a separate migration/rollback design before publication.

## Launch and update behavior

1. On initial network launch, cache the small bootstrap and create a local
   shortcut. Later launches use that shortcut and consult the configured share.
   A network shortcut itself requires network access; the local shortcut enables
   offline reopening after an initial successful launch.
2. Acquire a per-user bootstrap lock and read one complete manifest. Validate
   its schema, platform, build ID, archive path confinement, size, and hash format.
3. Copy a missing archive to `Downloads`, show progress, verify size/SHA-256,
   and extract into a unique staging directory. Reject archive path escapes.
   Validate `release.json`, packaged imports, and static assets using only the
   staged interpreter before renaming it to `Cache/<archive-key>`.
   Use a compact checksum-prefix directory for the physical cache and short
   staging paths to support stock PowerShell 5.1 path limits. Full checksums and
   logical build IDs remain verified in metadata; a prefix collision fails closed.
4. Launch that exact cached interpreter in a fixed local working directory.
   Keep its server console open as today. Each server and worker stays pinned
   to its build; publishing a release never changes an open process.
5. Mark a build successfully started only after an app readiness response
   identifies the expected build and sandbox. A readiness failure keeps the
   previous successful pointer and shows the failure. Use a 30-second startup
   deadline; on failure stop only the process tree started by this launch before
   offering another attempt. Never stop an existing sandbox owner.
6. If the share is unavailable or a new download fails verification, offer the
   last successfully started cached build with an explicit message. With no
   usable cache, show an actionable error and retain the user's data.
7. Reopening an already active sandbox opens its existing UI and reports that
   an update applies after the app closes. It does not start a second server,
   interrupt a run, or mark an active launch interrupted.

Release discovery uses a bounded share-connect/read attempt (10 seconds for the
small manifest), cancellable transfer progress for large archives, and preserves
the last cache after interruption. It never resolves dependencies on the client.
Retain all completed cached releases initially; automated deletion is deferred
so running binaries cannot be removed. Stale partial transfers can be discarded
under the bootstrap lock. Cache size management can follow actual usage.

## Runtime changes needed

- Build the two sibling Excel libraries as wheels and package them with pinned
  production dependencies from `uv.lock`; preserve their source identities.
- Replace the assumption that a movable `dbt.exe` entry point is usable. Invoke
  the pinned dbt CLI as `[sys.executable, '-m', 'my_project.dbt_cli', ...]` in a small
  helper; preserve existing model selection, variables, artifact isolation,
  error propagation, and manifest/run-results validation. The wrapper calls dbt's
  exported CLI once, avoiding its package initializer's runpy double-import warning.
  Keep Dagster orchestration.
- Keep app and validation subprocesses on `sys.executable`; isolate packaged
  execution from user Python paths and environment settings. Keep generated
  files outside the cached runtime.
- Guard each sandbox with an OS-held process lock **before** initialization can
  change run records. Bind the server to a loopback ephemeral port for packaged
  launches. Write an atomic local endpoint record containing port, PID, build,
  and sandbox identity; a second launch verifies it through the readiness API.
- Packaged default sandbox: `%LOCALAPPDATA%\ReportWorkbench\Sandbox`. Explicit
  workspace selection remains supported; existing development CLI defaults stay
  usable and old sandboxes are reused without moving or deleting them.
- `deployment.json` supplies only an optional initial shared-report directory.
  Apply it once for a new sandbox; existing `settings.json` and local choices win.
  An unavailable default share produces a warning and leaves local reports
  usable; the analyst can configure it later through Report folders.
  Record the build ID in launch records and expose it in the UI for support.

## Build and acceptance

Build on Windows x64: test/build the frontend; build app and sibling wheels;
export pinned production dependencies; populate a clean portable runtime;
write provenance/notices; run an actual report from a relocated directory with
spaces and a clean PATH; create the archive and manifest only after success.
No checkout, sibling source directories, Node, uv, or installed Python may be
available to the relocated acceptance process. The builder may use these tools.

Acceptance includes first launch from UNC, offline reopening, corrupted and
interrupted downloads, duplicate launches, starting two different sandboxes,
publish/rollback while an older app is running, shared/default folder retention,
and a complete report with real dbt/DuckDB/Excel outputs. Check that the package
and deployment share receive no runtime data writes. Run under a standard user
with the intended corporate script policy and no internet access.

Release publication remains a separate maintainer action. A successful local
build does not automatically deploy anything to a shared network.

## Limits and implementation discretion

No MSI installer, Windows service, schedules, approval portal, automatic sandbox
migration, or background replacement of a running application in the first cut.
SHA-256 detects transfer corruption; deployment trust comes from existing share
permissions. Signing can follow organizational requirements; this design does
not introduce a new signing infrastructure. Builders may choose the exact pinned
3.12 distribution artifact, progress presentation, and bootstrap module layout
within the contracts above. Stage 1 relocation is a release gate: if the selected
runtime cannot run the real report after moving, revise the runtime choice before
calling the package ready. Independent bootstrap/cache implementation can proceed
while the native verification is pending; it does not satisfy that gate.
