# Workflow canvas follow-ups

UX1 and UX2 cover the [stage menu, node cards and layout](../UI.md#workflow-canvas).
Keep node types neutral and use labels and icons
to distinguish them. Preserve run status, check results and selection cues.

## UX3 — Trace dependencies and add a connected node

- [ ] When an analyst opens a node, highlight its upstream and downstream
  paths. Keep unrelated branches visible but subdued. Provide a way to show
  all paths again. Follow execution edges from `edgesFor`. Show comparison
  links only while inspecting checks.
- [ ] While connecting ports, highlight valid targets. Use the existing type
  registry, cycle detection and connection rules. Describe incompatible inputs
  in text and keep keyboard connections and Escape working.
- [ ] Add a keyboard-accessible **Add next node** action beside an output.
  Offer compatible built-ins and enabled add-ons. Reuse the naming dialog.
  Create and connect the node in one edit after the name is confirmed.
  Use the chosen parent for starter SQL and workbook or mail selection.
  Canceling or rejecting a connection must leave the draft untouched.
- [ ] Keep inspection separate from Ctrl/Cmd-click and Space for **Run selected**.
  Highlighting a path must never add anything to a run.

Test with two workbooks, a shared input, a SQL join and a direct report.
Adding SQL from the second import should read that import alone. Verify both
Outlook branches, incompatible file types, disabled add-ons and a cycle attempt.

## UX4 — Navigate larger reports

- [x] Add zoom, reset to 100% and drag-to-pan on empty space. Keep node
  movement and port connections accurate at different scales.
- [ ] Add fit to view. Include ports and check cards in the bounds and
  verify the result after resizing the inspector.
- [ ] Search by asset name, type and output. Bring the result into view and
  open its settings without modifying the run selection.
- [ ] Collapse a stage into a summary with asset, failure, check and selection
  counts. Preserve the actual dependency endpoints. Expand a stage when
  navigating to a hidden search result or failed check.
- [ ] Keep collapse and search local to the view. Preserve saved positions,
  report configuration and execution behavior.

Verify the monthly sales demo and a 30-node report in both themes, with the
inspector open and on a narrow screen. Check that toggling a stage restores
the original positions and that a collapsed failure remains discoverable.
