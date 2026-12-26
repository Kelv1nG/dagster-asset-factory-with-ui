# Outlook Mail and Outlook Attachment Nodes Implementation Plan

## Goal

Search Outlook once and save the selected email as a local `.msg`. Publish each chosen attachment as an independent asset with an optional network fallback and its own processing branch.

## Workflow

```text
Outlook Mail
├── Outlook Attachment · sales.xlsx ──────→ Import workbook data
├── Outlook Attachment · inventory.xlsx     Saved for later
└── Outlook Attachment · briefing.pdf ────→ PDF processing when configured
```

### Outlook Mail

- The node configures mailbox, folder and exact subject. The collapsed Search options contain optional sender and **If multiple emails match**. **Require one match** is the default. **Fetch most recent** uses a unique latest Outlook received timestamp across the complete result set. Ties, unreliable timestamps, and incomplete searches fail the node.
- Resolve subject expressions using the run's reporting period. Save the selected Outlook message once as a native `.msg` with its embedded attachments in the report's local workspace. Record the archived message and received time in a durable result for this source and period.
- A completed search with zero matches records a successful **No matching Outlook email** outcome so downstream Outlook Attachment nodes can evaluate their fallbacks. Provider errors, ambiguity, and archive failures block downstream processing and cannot be interpreted as a confirmed miss.
- Full runs use the message outcome produced in the same run. An Outlook Attachment-only run reuses the published Outlook Mail outcome for its period. A new confirmed miss takes precedence over an older archived match.

### Outlook Attachment

- Each node connects to one Outlook Mail source and configures one exact attachment filename, one saved filename, and one optional full UNC fallback path. Resolve period expressions in the attachment name and UNC path. One node produces one asset. Match filenames case-insensitively and require exactly one matching attachment.
- Extract from the selected archived `.msg` so the same attachment can be retried independently of the live mailbox or the other items. Use the fallback path only when the upstream search recorded a completed miss. A missing, duplicate, or invalid attachment fails that branch. A bad fallback or a missing fallback on a confirmed miss also fails that branch. Preserve the last published file when a refresh fails.
- Support `.xlsx`, `.pdf`, `.ppt`, and `.pptx` attachment assets. Validate the expected file format and preserve the file extension when staging and naming. Existing Excel imports accept `.xlsx` attachment sources. Other formats can be saved and opened or downloaded independently. A compatible processing add-on can depend on an Outlook Attachment asset and read its published file.
- Assets and Run activity show **Retrieved from** as **Outlook email** or **Network fallback**, with the retrieval time and the saved message path when applicable. Store this with the specific asset publication so historical runs keep their own provenance.

## Report configuration

```yaml
sources:
  close_mail:
    outlook:
      mailbox: reports@example.com
      folder: Inbox
      subject: 'Close {{ reporting_period.calendar_end:YYYY-MM-DD }}'
      on_multiple: most_recent
  sales:
    attachment:
      mail: close_mail
      filename: sales.xlsx
      output_filename: sales.xlsx
      fallback_path: '\\server\share\sales.xlsx'
  inventory:
    attachment:
      mail: close_mail
      filename: inventory.xlsx
      output_filename: inventory.xlsx
  briefing:
    attachment:
      mail: close_mail
      filename: briefing.pdf
      output_filename: briefing.pdf
steps:
  raw_sales:
    type: excel_table
    source: sales
    sheet: Sales
    columns: [region, sales]
    target_table: inputs.sales
```

Outlook Mail and Outlook Attachment both live under `sources` and keep the existing `source:<name>` asset IDs. Outlook Attachment entries link to their Outlook Mail source through `attachment.mail`. Processing add-ons can declare an Outlook Attachment dependency with `depends_on: ["source:briefing"]`. A standalone outlook or attachment workflow may have `steps: {}`. Existing workbook source settings are unchanged.

## Implementation and verification

### 1. Separate message selection from file extraction

- [x] Keep the Classic Outlook adapter and provider hook. Export native `.msg` from the selected message. Add an adapter method to extract a named attachment directly from a saved Outlook item.
- [x] Move message selection into the Outlook Mail asset. Publish a durable period-scoped match, miss, or failure outcome. Keep archive files local and preserve prior archives.
- [x] Implement one Outlook Attachment asset per entry, with independent atomic publication, optional UNC fallback, and stable asset identity. Validate format before publishing.
- [x] Verify newest selection, ambiguity, archive reuse, confirmed misses, and provider errors with a fake Outlook adapter.

### 2. Connect the nodes and expose file provenance

- [x] Wire mail-to-attachment Dagster dependencies and reuse checks. Keep existing file and Excel source behavior. Allow compatible add-ons to depend on attachments without changing how their existing dependencies run.
- [x] Publish normal artifact receipts for each attachment, with origin, timestamps, optional saved message path, and validated file paths. Support PDF and PowerPoint downloads without allowing arbitrary paths or changing Excel report delivery.
- [x] Verify that one failing attachment does not overwrite its prior file or prevent sibling attachments from publishing. Verify a selected import uses one `.xlsx` attachment and historical output receipts retain their origin.

### 3. Revise Workbench and rollout docs

- [x] Add separate **Outlook Mail** and **Outlook Attachment** entries to the node menu, graph edges, and inspectors. Replace the grouped attachment editor with a single-file Outlook Attachment form. Keep sender and match policy in the Outlook Mail inspector.
- [x] Show each attachment's output and origin in Assets and Run activity. Test connecting, editing, and viewing the split workflow. Document settings, run behavior, and example YAML.
- [x] Run the frontend suite, focused Python tests, and Dagster definition checks.
- [ ] Verify live behavior with a signed-in Classic Outlook profile, an example message, and an accessible UNC fallback.
