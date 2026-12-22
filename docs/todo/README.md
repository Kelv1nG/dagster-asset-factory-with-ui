# Reporting roadmap

Phase 1 connected tables directly to Excel templates. [Phase 2](02-partial-publication.md)
added [partial publication and freshness checks](../REPORTS.md#publication-and-freshness).

## Development period — experimental schemas (0.x)

1. [Phase 2.1 — Configuration versioning](02.1-configuration-versioning.md) (implemented)
2. [Phase 3 — Report cycles, retries and revisions](03-report-cycles.md)
3. [Phase 4 — Scheduling and unattended execution](04-scheduling.md)

During development, breaking configuration changes may require manual updates.
Document each change and update examples and compatibility tests. Schema versions
advance when the report format changes, independently of phase numbers and
Workbench releases.

Use the same execution rules for manual and scheduled work. The report owns
defaults, a node can override applicable defaults, and a schedule supplies the
time window. Show effective values beside inherited settings.

## After Phase 4 — stable configuration baseline (v1.0)

The [stable configuration baseline](stable-configuration-baseline.md) is a
separate milestone after scheduling is complete. Review the full report format
and publish schema v1.0 as the first supported baseline.

## Future releases — migration support required

Every incompatible change after v1.0 must ship with a documented, tested
migration path for reports using earlier stable schemas. This commitment
starts with v1.0 and excludes experimental 0.x and unversioned reports.
