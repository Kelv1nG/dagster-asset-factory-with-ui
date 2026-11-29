# Resizable workspace panels

User requested adjustable canvas, asset settings, and the run panel below.
Use two small Svelte resize handles with no new dependencies: a column divider
between canvas/settings, and a row divider above Run activity. A fixed available
workspace height lets resizing the lower panel reallocate space to the canvas.
Keep minimum usable sizes, stack columns on narrow screens, support arrow keys
and double-click reset, and remember display sizes in localStorage. These sizes
are independent of report configuration and must not mark a report dirty.

- [x] Pin default, persistence, bounds, and resize interaction behavior with tests.
- [x] Implement ResizeHandle and WorkspacePanels components and sizing helpers.
- [x] Let canvas, settings, and activity content scroll inside their resized panes.
- [x] Rebuild the bundled frontend, run UI and relevant Python checks, and document.

Verified: production build without compiler warnings; all 16 frontend scenarios,
including drag/keyboard bounds, reset, remembered sizes, computed grid tracks,
collapse/restore, narrow layouts, and existing editor/run behavior. Both Python
static-asset serving tests pass, as do lint, formatting, and type checks. No new
dependencies or report-engine changes. Live browser layout verification remains
unavailable because this environment prohibits local server sockets.
