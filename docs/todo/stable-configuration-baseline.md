# Stable configuration baseline — report schema v1.0

**Planned after [Phase 4](04-scheduling.md).** Completing Phase 4 triggers a
review. The baseline takes effect when Workbench publishes the v1.0 report
schema and its compatibility policy.

## Before declaring v1.0

- [ ] Review the complete report definition, including sources, transformations,
  publication, delivery, execution and retry settings. Document how separately
  stored schedules reference reports.
- [ ] Document field meanings, defaults, validation rules and inheritance
  between report settings and node overrides.
- [ ] Publish versioned examples and reference fixtures for full, partial,
  retried and scheduled runs. Record expected workbook values and delivery
  behavior so later releases can verify compatibility.
- [ ] Publish manual guidance for bringing experimental and unversioned reports
  to v1.0. Automated conversion of those reports is optional.

## Release policy from v1.0 onward

Compatible releases continue to load existing stable reports without requiring
an upgrade. Before shipping an incompatible change, provide a supported migration
path from each earlier stable schema, including upgrades that skip releases.

- [ ] Document what changes, how to upgrade and how to recover the original
  definition if the upgrade fails.
- [ ] Test migrations against the reference fixtures. Verify that existing
  behavior is preserved or that changes requiring user review are identified
  before execution. Pay particular attention to retry and delivery defaults.
- [ ] Verify that failed upgrades leave the original files intact and that
  unattended runs cannot silently rewrite shared reports.

Choose the migration tooling before the first incompatible change to a stable
schema. The v1.0 commitment applies to the report format independently of the
Workbench application version.
