# Workspace panels design

## Intent

Keep the workflow canvas usable while analysts inspect a run. Run Activity and Diagnostics are separate tabs in the lower panel. The canvas and lower panel have independent height controls. Increasing the canvas height pushes the lower panel down and the page scrolls normally. The Configuration pane remains usable in a short layout by scrolling its fields inside a bounded pane.

## Behavior

- The lower panel offers **Run Activity** and **Diagnostics** tabs for the same selected run. Run Activity contains status, structured log messages, errors, and published files. Diagnostics contains raw process output (`run.console`) and any engine warning. Empty states explain when each tab has no content. Status and Cancel run remain accessible regardless of the selected tab.
- The two tabs use tab/tabpanel semantics and keyboard navigation. Switching tabs does not change the selected run, interrupt a run, or discard published-file links. The existing Show/Hide control still collapses the lower panel; opening a tab expands it.
- The divider below the canvas changes its visible height, starting at 520 px and allowing growth beyond the viewport without a viewport-based maximum. The page, not the workspace grid, scrolls to reach the lower panel. When the canvas is shorter than its graph, the graph scrolls inside it so nodes remain reachable.
- A second divider below Run Activity changes that panel's height independently, starting at 260 px. Both handles retain pointer, keyboard, and double-click behavior. Canvas height joins the saved browser preferences; older preferences load with the default canvas height.
- The canvas graph retains its dynamic drawing bounds. Dragging a node remains aligned when the page or internal canvas scrolls during the drag.
- On desktop, Configuration stays beside the canvas while the page scrolls, capped at 650 px and the usable viewport height; its fields scroll inside. On narrow screens, the canvas and Configuration stack, with Configuration capped at 320 px.

## Scope

Change the workbench frontend and its packaged static build. Keep report data, runs, and existing panel preference keys unchanged; add `canvasHeight`. Update UI guidance and exercise the interactions in frontend tests.
