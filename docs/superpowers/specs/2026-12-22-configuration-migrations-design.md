# Configuration migrations — deferred design notes

[Phase 2.1](../../todo/02.1-configuration-versioning.md) covers versioning
and compatibility detection. Experimental schemas remain at 0.x through
Phases 3 and 4. The [stable configuration baseline](../../todo/stable-configuration-baseline.md)
defines when migration support becomes a release requirement.

The ideas below are options for the first incompatible change after v1.0.
They do not require building a migration engine or demo during development.

## Approach to evaluate

- Use one ordered migration chain for the whole report. Each step handles
  one schema transition, with built-in node conversions grouped by type.
- Convert safe changes in memory. Persist them only on explicit upgrade or
  save. Requiring manual upgrades before every run creates administrative
  work, while writing on open risks changing shared definitions unexpectedly.
- Stop when a conversion needs human judgment. Preserve unknown add-on
  settings and never infer the meaning of an arbitrary SQL binding.
- Preview changes, check the stored revision under the report lock and back
  up original files before writing. Keep read-only and unattended access
  free of automatic writes.
- Test ordered upgrades across skipped versions, repeated loads, conflicts,
  failed writes and recovery against the stable reference fixtures.

Revisit these choices when the first stable schema change is known.
