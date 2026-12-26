# API table phase 2 — optional unnesting

**Deferred.** Phase 1 keeps one row per selected API record. Objects and lists
stay as JSON in DuckDB and as compact text in the Excel inspection workbook.
The controls and settings below are proposals for a later release.

## What users should be able to choose

Keep **Advanced** closed for ordinary imports. Offer independent controls for
projecting object fields and expanding a list. Neither runs automatically.

```json
[
  {"id": "A1", "data": {"outernest": {"innernest": {"field": "blue"}}},
   "items": [{"sku": "a"}, {"sku": "b"}, {"sku": "c"}], "tags": ["x","y","z","w"]},
  {"id": "A2", "data": {}, "items": [], "tags": null}
]
```

| Choice | Example output columns | Rows |
| --- | --- | ---: |
| Keep nested (default) | id, data, items, tags | 2 |
| Flatten selected object fields | id, data__outernest__innernest__field | 2 |
| Expand items, retain empty parents | id, items__sku | 4 |
| Expand items, drop empty parents | id, items__sku | 3 |

Paths start inside each record selected by Rows location. Join the original
keys with `__`. Store keys as lists to preserve literal dots. Validate names
case-insensitively and reject collisions with literal keys containing `__`.
Missing leaves become NULL. Preserve an original object only when selected.

## Prevent accidental multiplication

Expanding items and tags together would turn A1 into 12 combinations and
inflate any sum of the parent amount. Allow one list per result. Keep list
order and duplicates. Leave deeper arrays nested. A scalar element uses the
list's column name. Keep empty, missing and null lists as a single row with
null child fields by default. Make dropping these rows an explicit choice.

Require the user to select which parent fields to repeat. Avoid repeating a
large containing object. For separate item and tag tables, reuse the saved
input through two SQL transforms keyed by order ID. For totals, aggregate
in SQL without copying the parent columns into a detail workbook.

## Preview and enforce costs

Use the last validated input for the report, period, variant and node when
available. Show input and output rows, multiplier, output cells and estimated
bytes of repeated parent fields. Label the source of the estimate. Do not
fetch the API again to preview. Recalculate on actual data before allocating
rows. Sum `max(1, length)` per list when keeping empty parents, otherwise sum
the lengths. Count extra copies of each retained parent in UTF-8 bytes.

Proposed initial ceilings are 100,000 expanded rows, 1,000,000 output cells
and 32 MiB of repeated parent values. Allow a lower row limit. Benchmark
against real workloads before release. Reject over-budget work before writing,
preserve prior results and suggest fewer fields, aggregation or keeping JSON.

## Acceptance checks

- Verify all four row counts above and the exact flattened names.
- Test scalar and nested lists, missing values, ambiguous names and duplicate items.
- Test each limit and one unit beyond, including a changed API response after preview.
- Verify existing definitions stay nested without edits and previews make no requests.

See the [design and examples](../superpowers/specs/2026-12-23-api-table-design.md)
and [implementation tasks 6 and 7](../history/plans/2026-12-23-api-table.md#6-later--project-selected-object-fields).
