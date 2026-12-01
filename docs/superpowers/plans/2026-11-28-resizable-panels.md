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

## Vertical canvas follow-up on November 29

The user requested a canvas that extends downward and makes the page scroll.
Removed the fixed workspace height in favor of a minimum height and content-sized
editor row, including the narrow-screen layout. The canvas leaves room below the
lowest node. Node dragging includes page-scroll offsets so scrolling during a
drag does not lose vertical movement. Existing size preferences remain supported.

Three compiled-UI regressions failed before implementation and now pass; all 24
frontend scenarios pass. The Python static-asset serving check also passed.
Live browser verification on Windows confirmed page height grows as a node moves
down, canvas scrollHeight equals clientHeight vertically, horizontal scrolling
remains available, and the 500px stacked layout grows with the canvas.
The compiled frontend was rebuilt. Existing release ZIPs were not rebuilt.

Read-only review found a scroll-then-release case with no final pointer movement.
The new regression reproduced it; applying the final position on pointerup fixed
it and all 24 frontend tests passed afterward. Minor deferred: with a content-sized
editor, the resize grip above Run activity remains stationary while changing its
height; a grip on the moving bottom edge would provide clearer visual feedback.
