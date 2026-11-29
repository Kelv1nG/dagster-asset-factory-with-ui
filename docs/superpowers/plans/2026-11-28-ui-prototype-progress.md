# UI prototype progress

User requested a workable initial prototype and explicitly asked to avoid
overengineering. Implement as a local spike using existing dependencies.

- [x] Independent workspace initialization and report configuration API.
- [x] Editable workflow graph, node settings, and asset view.
- [x] Real manual execution, progress, persistent history, and file download.
- [x] Windows launcher and usage documentation.
- [x] Verify real October output, failure handling, persistence, and UI behavior.

Environment: no usable Git metadata; package registry DNS unavailable. Reuse the
installed Python environment and bundled static frontend instead of introducing
an unbuildable npm/FastAPI dependency chain. No hosting or publication.

Verified: six sandbox/API tests (including real 1400 October total, failed SQL
preserving published output, interrupted launches, and history reopening), graph
tests, lint, formatting, type checks, and `dg check defs`. DOM interaction checks
using locally cached jsdom exercised the actual app script: settings, SQL edits,
dependency joins, cycle rejection, adding/removing nodes, saving, launch, and
history. A fresh review found a month-selection race while preparing a run;
the month input is now disabled during async save/launch work.

Full regression suite passed: 69 tests in 146.801 seconds. The refreshed focused
UI suite passed all six tests after the interruption test was added. Live HTTP
preview cannot bind sockets in this environment. Firefox headless also fails to
start here. Windows launcher execution remains unverified on this Linux host;
there is no installer in this prototype.
