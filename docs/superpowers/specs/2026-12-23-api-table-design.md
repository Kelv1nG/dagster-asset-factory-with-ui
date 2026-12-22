# Import API table

**Proposal** — Give analysts one node that reads an API and produces an ordinary Workbench table. Workbench automatically uses one private Requests authenticator across all API nodes. Workbench handles the request, table conversion and publication.

## What an analyst does

1. Add **Import API table** under Processing. Paste `https://sales.example.com/v1/orders` into **URL**. The destination defaults to `inputs.orders` for a node named `orders`.
2. Leave **Advanced** closed for typical responses. If the response contains several possible top-level lists, use **Advanced → Rows location** to choose one. Lists inside an order stay in that order’s row.
3. Run the node. Inspect the workbook in Assets or connect the table directly to **Transform with SQL** or **Build Excel report**. One import can feed multiple consumers.

The resulting entry under `attributes.steps` can be as short as this.

```yaml
orders:
  type: api_table
  url: https://sales.example.com/v1/orders
  target_table: inputs.orders
```

### Where the rows come from

A records path tells Workbench how to reach the list of rows inside a JSON response. Each dot moves one level deeper. The response below contains two orders and a separate list of customers.

```json
{
  "data": {
    "orders": [{"id": "A1", "units": 2}, {"id": "A2", "units": 5}],
    "customers": [{"name": "Mia"}]
  }
}
```

Entering `data.orders` in **Rows location** selects just the two order rows. A plain list of orders or a response like `{"data":{"items":[{"id":"A1","units":2}]}}` needs no setting.

These optional settings select the orders in the example, filter by reporting period and define a stable schema.

```yaml
  records_path: data.orders
  params:
    from: "{{ reporting_period.calendar_start:YYYY-MM-DD }}"
    to: "{{ reporting_period.calendar_end:YYYY-MM-DD }}"
  fields:
    id: VARCHAR
    units: INTEGER
```

The built-in step takes no incoming edges and produces `duckdb`. File source registrations in [the typed node contract](../../REPORTS.md#typed-sources-and-processing-nodes) require a file output. Keeping this as a root processing step avoids inventing a raw JSON artifact, another dependency and a second run button. Keep HTTP and conversion separate in Python so a future snapshot feature can reuse them.

## Nested data

**First release — keep one row per selected record.** Each top-level field gets a column. Keep objects and arrays intact as DuckDB JSON. In the Excel inspection workbook each nested value appears as compact JSON text in one cell. No extra sheet, repeated parent rows or automatic expansion. A nested array within a selected row is never a candidate for automatic row selection.

For example, these two orders illustrate both kinds of nesting.

```json
[
  {
    "id": "A1",
    "data": {"outernest": {"innernest": {"field": "blue"}}},
    "items": [{"sku": "a"}, {"sku": "b"}, {"sku": "c"}],
    "tags": ["x", "y", "z", "w"]
  },
  {"id": "A2", "data": {}, "items": [], "tags": null}
]
```

The default Excel output has two rows. A blank cell represents SQL NULL. Empty objects and lists remain distinct.

| id | data | items | tags |
| --- | --- | --- | --- |
| A1 | `{"outernest":{"innernest":{"field":"blue"}}}` | `[{"sku":"a"},{"sku":"b"},{"sku":"c"}]` | `["x","y","z","w"]` |
| A2 | `{}` | `[]` | |

Excel has a [32,767-character cell limit](https://support.microsoft.com/en-us/excel/excel-specifications-and-limits). When a JSON cell exceeds that limit, keep the complete value in DuckDB, write `[JSON too long for Excel — full value in DuckDB]` in the inspection cell and report the number of affected cells. Never silently cut a JSON value in half. Template-based Excel reports keep their existing limits. Use SQL to project smaller fields when needed.

### Later — choose what to unnest

Keep the default unchanged. Offer two independent controls under **Advanced**. Paths start inside each selected record, so `records_path` is excluded from generated names. Use the keys as written, joined by `__`.

| Option | Output for the example | Rows |
| --- | --- | ---: |
| Keep nested | Original fields with compact JSON in Excel | 2 |
| Flatten selected object fields | Select `data.outernest.innernest.field` to get `data__outernest__innernest__field` containing `blue` and a blank | 2 |
| Expand one list | Select `items`, carry only `id` and extract `sku`. Output `id` and `items__sku` with A1 repeated three times and A2 retained once | 4 |
| Expand one list and drop empty parents | Same selection, excluding A2 | 3 |

Flattening objects adds columns without multiplying rows. Require explicit leaf selection, so a new field from the API cannot silently widen an existing projection. Omit the original object from the projection unless selected separately. Preserve missing leaves as NULL. Reject collisions with retained or generated names ignoring case, including literal keys containing `__`. Store paths internally as lists of exact keys so dots inside keys remain unambiguous.

Array expansion is opt-in and allows **one list per result**. Default to keeping empty, missing or null lists as one parent with null child fields. Give users the option to drop those parents. Preserve list order, keep duplicate elements and support scalar lists in one value column named after the list path. Leave deeper lists nested. Choose the parent fields to repeat explicitly. Avoid copying large JSON columns by default.

**Why only one list?** A1 has three items and four tags. Expanding both together would yield twelve combinations for one order, potentially overstating totals. For separate item and tag tables, branch from the saved import into two SQL transforms keyed by order ID. This reuses one API fetch. Aggregate or count items in SQL when only totals are needed.

### Bound expansion cost before writing

- Calculate the exact output count from all selected lists before building rows. With empty parents retained, each parent contributes `max(1, list_length)` rows. Otherwise it contributes `list_length`. Also count projected columns and estimate repeated parent bytes. A few large parent fields can dominate memory.
- Show input rows, projected rows, multiplier, projected cells and estimated repeated bytes in the expansion preview. Use the last validated nested table where available, label the source period and variant, and avoid a second HTTP request. If no compatible table exists, show that the estimate is unavailable. Always repeat the check on the actual run.
- Proposed starting limits for opt-in expansion are 100,000 output rows, 1,000,000 output cells and 32 MiB of repeated parent values. Validate with representative workplace data before release. Let users lower the row limit. Refuse over-budget results before materialization, preserve previous output and suggest selecting fewer fields, keeping JSON or aggregating. No partial tables.
- The first release also checks the shape of the inferred or selected table before constructing a dense frame. A small JSON document with many sparse keys can otherwise require millions of empty cells. Respect the [worksheet limits](https://support.microsoft.com/en-us/excel/excel-specifications-and-limits) of 16,384 columns and 1,048,575 data rows plus the header. Start with the same 1,000,000-cell budget for API imports.

## One private authenticator

Authentication is built into the backend execution path. The editor has no authentication field, selector, setup panel or anonymous switch. The workspace API exposes no authenticator metadata. A saved report cannot choose, supply or disable authentication.

The deployment supplies a single isolated file at `%LOCALAPPDATA%\ReportWorkbench\authenticator.py`, outside the checkout and shared reports. It contains only the existing import and declaration. The example uses a placeholder library.

```python
from company_auth import authenticator

AUTH = authenticator
```

If the existing library provides a class, use `AUTH = CompanyAuth()` after importing it. The library must be importable in the worker runtime. Workbench passes the existing object directly to `session.get(url, params=params, auth=AUTH, ...)`. The URL always comes from the node. No custom factory, discovery, registration or manifest edits are needed.

Load only that trusted local file when the API step runs. Keep report directories out of the import path. Pin the file digest privately for the run and reject mid-run changes. A change invalidates API tables automatically. Keep the file, its path, live objects and credentials out of report snapshots, public responses and logs.

## First release

These are proposed defaults pending a representative API response.

| Decision | Behavior |
| --- | --- |
| Request | One HTTPS GET for a complete JSON result. The node supplies the full HTTPS URL and optional non-secret string parameters. Keep query parameters in `params` and credentials out of the URL. Only parameter values support the restricted period and variant grammar. |
| Rows | An explicit `records_path` follows dot-separated object keys to the row list. Use `$` to keep a single top-level object as one row with its nested values intact. Otherwise accept a root array or a single array under `data`, `items`, `results`, `value` or `data.items`. When multiple arrays exist in the envelope, stop and ask for **Rows location**. Never guess from the first array. Reject missing paths, scalar rows and duplicate JSON keys. Preserve row order. No array indexing or wildcard expansion. |
| Automatic columns | Take the union of keys in first-seen order. Missing or null values become SQL NULL. Preserve strings including leading zeroes. Infer BOOLEAN, BIGINT or DOUBLE for consistent native values, with VARCHAR for null-only columns. Objects and lists become JSON columns. Reject mixed scalar and container types in one column, out-of-range numbers, incompatible scalar types and blank or case-colliding names. |
| Explicit columns | Use the ordered field-to-type map to select fields. Apply existing Workbench conversions to scalars. Allow `JSON` for objects and arrays, including columns with no non-null values. Ignore unselected fields. A field missing from every nonempty row is an error. An empty array publishes a zero-row table only with an explicit schema. Otherwise preserve the previous output and explain how to define columns. |
| Publication | Use the selected period and variant, existing DuckDB destination checks and `publish_input`. Publish an inspection workbook in Inputs. A full run or a run of this node fetches fresh data. A downstream-only run uses a validated table under existing freshness rules. No live requests on open, save or definition loading. |
| Failure | Reject redirects, HTTP failures, partial content, invalid JSON, oversized results and conversion failures before publishing. Retain the shared publisher's existing behavior if workbook export fails after the database commit. Mark the run failed and require a rerun. |

Start with endpoints documented to return all rows in one response. Fail on recognized continuation signals (`Link` with `rel=next`, nonempty top-level `next` or `next_cursor`, or `has_more: true` on an envelope). Vendor-specific pagination can be invisible to the client. Confirm the first real endpoint's paging contract before rollout. If it pages, implement its continuation rule and test completeness before using it. Defer general pagination, POST bodies, interactive sign-in, raw snapshots and a separate live preview.

## Trust and visibility

- A report saves the URL, table destination and non-secret import settings. Keep credentials, import paths, executable code and header configuration out of reports. Query values are saved in plain text, so label them as public settings.
- Proposed safeguard for shared definitions — show the HTTPS host and port in the node and let the user trust that destination once on this machine. Workbench remembers the choice locally. Changing only the path needs no further action. A report cannot grant itself trust. Check the destination before loading authentication, disable redirects and keep certificate verification on.
- Limit connection and read inactivity to 5 and 30 seconds respectively. Cap decoded response bytes at 10 MiB. Return the node, stage and HTTP status when available. Exclude request URLs, headers, response bodies, cell values and authenticator exception text from diagnostics. The authentication library must also avoid logging secrets. Imported rows are report data and will be visible in the table and inspection workbook.
- If private authentication is unavailable, fail the API import before sending anything. Show a generic setup error, keep reports editable and let unrelated work run. Preserve existing version 1 manifests and schema `"0.1"` reports. Reserve `api_table` as a built-in ID and check private registrations for conflicts before upgrading.

The design follows [Requests authentication](https://requests.readthedocs.io/en/latest/user/authentication/), [Requests redirect and timeout behavior](https://requests.readthedocs.io/en/latest/user/quickstart/#redirection-and-history) and [OWASP guidance on approved destinations](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html).
