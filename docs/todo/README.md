# Reporting roadmap

Phase 1 makes direct table connections the Excel template context and validates
single-row SQL outputs. A failed upstream asset still blocks its descendants.
The following plans describe later work. They are proposals, not current settings.

1. [Phase 2 — Partial publication and freshness](02-partial-publication.md)
2. [Phase 3 — Report cycles, retries and revisions](03-report-cycles.md)
3. [Phase 4 — Scheduling and unattended execution](04-scheduling.md)

Use the same execution rules for manual and scheduled work. The report owns
defaults, a node can override applicable defaults, and a schedule supplies the
time window. Show effective values beside inherited settings.
