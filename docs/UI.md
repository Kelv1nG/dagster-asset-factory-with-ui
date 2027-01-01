# Report Workbench analyst guide

For an explanation of how the browser, API, report workers, and Dagster interact,
see [how the app works](ARCHITECTURE.MD).

The app runs locally with a compiled Angular UI. The packaged Windows entry point
is **Open Workbench.cmd**, followed by its local desktop shortcut; Python and app
dependencies are included. See [Windows packaging](PACKAGING.md) for packaging
and its remaining rollout checks. Analysts do not need Node.js, npm, or
a separate frontend server.

For source development, use an existing Python environment. From the project
folder, launch:

```bash
uv run python -m report_workbench --workspace ./analyst-sandbox
```

The older `python -m report_workbench.ui` command still accepts the same options.
On Windows, `launch-ui.bat` starts the same app. Pass a workspace directory as its
first argument, or use the default `analyst-sandbox` next to the launcher.
The launcher also loads [local add-ons](REPORTS.md#local-add-ons) when configured.
For example, `launch-ui.bat "%USERPROFILE%\Documents\My Report Sandbox"` opens
an analyst-owned folder outside the application directory.
Python 3.12, uv, and the existing project dependencies must already be installed.
The launcher does not install those prerequisites. Alternatively, use the
environment's Python directly: `python -m report_workbench --workspace <folder>`.

Source development opens at http://127.0.0.1:8765; packaged launches choose a free
local port. The app defaults to a dark theme; the
sidebar's appearance button switches between dark and light, and remembers the
choice in the browser. `--no-browser` disables opening it;
`--port` changes the port. Keep the console open while running reports.

Open `/docs` on the same address to explore and try the FastAPI endpoints. The
documentation assets are bundled locally. Requests use typed models in
`src/report_workbench/api/schemas.py`; routes are grouped in `api/workspace.py`,
`api/reports.py`, and `api/runs.py`. These call the service in `workspace.py`.
`ui.py` owns the sandbox and serves the application through Uvicorn.

## Configuration compatibility demo

From the repository root, create a disposable sandbox in a **new directory**.
The first command refuses to overwrite an existing folder. Choose another
directory to repeat the demo.

```powershell
uv run --locked python tools/demo_configuration.py .cache/compatibility-demo
uv run --locked python -m report_workbench --workspace .cache/compatibility-demo
```

Open **Reports** to compare the five states.

| Demo report | Status | What you can do |
| --- | --- | --- |
| `monthly_sales` | Ready | Run October 2026 and verify the total of 1,400. |
| `archived_sales` | Upgrade required | Inspect the older schema and read the manual update guide. |
| `future_sales` | Newer Workbench required | Open the definition with a release supporting its schema. |
| `legacy_sales` | Unsupported configuration | Review the unversioned definition before assigning a version. |
| `invalid_sales` | Invalid configuration | Inspect the YAML error and its location. |

The four blocked entries are diagnostic fixtures. **Select visible** includes
only compatible reports. Choose **Inspect** to read the definition, its path
and the reason it is blocked. The preview shows at most the first 256 KB.
After fixing a file externally, select **Refresh reports**. See the
[manual update guide](REPORTS.md#configuration-versions).

When no report is compatible, Workbench opens the library. **Create report**,
**Report folders** and **Run history** remain available. Open a previous run
to access its registered outputs even when its current definition is blocked.

## Workspace ownership

New workspaces start without reports. To try an example, copy the entire
[monthly_sales](../src/report_workbench/examples/monthly_sales) or
[single_row_report](../src/report_workbench/examples/single_row_report) folder
into the Local or Shared reports folder shown in **Report folders**. Keep the
folder name and the files inside it together, then reopen Workbench to pick up
the copy. Workbench never copies the archived examples automatically. You can
move out existing sample copies, and they stay out after restarting.
The workspace also contains `output` (generated files), `workspaces` (working
databases), `state` (Dagster history and captured logs), `runs` (launch journals),
and `execution` (cached report snapshots, service ownership and asset status).
Report and output folder preferences are saved in `settings.json`. Existing
`resources` outputs remain readable without being moved.
Use different workspace paths for independent analyst sandboxes. Only one app
instance should open a given workspace at a time.

Application startup holds an operating-system lock on its sandbox before loading
run records. Reopening a running sandbox uses its existing loopback UI; a stale
endpoint from a crashed process does not prevent recovery. Packaged launches use
an automatically assigned loopback port and expose their build ID for support.

## Create a report

Click **Create report** in the sidebar, enter a unique name, choose Local or
Shared, and select a reporting period type. The report opens with **Workbook
source → Import workbook data → Build Excel report** connected. To change the
type of an existing report, use **Reporting period type** next to the period
picker and save the report. The picker offers a day, month, quarter, or year
according to that setting.
Set the workbook path, worksheet and column headers, then set the report's
template path and connect its inputs. Replace the starter's `Column1` header with a name
from your workbook. You supply the workbook and template; the starter
does not include sample files. Paths can be absolute, or relative to the report
folder shown in the header.
Workbook paths can include the same reporting-period date expressions as Excel
column headers, for example `\\server\share\{{ reporting_period.calendar_end:MMDD }}\sales.xlsx`.
The selected reporting period determines the path.

For a Workbook source node, **Saved copy filename** controls the workbook
copied into the period's `sources` output folder. New nodes keep the original
filename by default; choose **Use custom filename** to give the copy a
different `.xlsx` name. The asset name stays the same. Existing reports that have no filename
setting continue using `<asset name>.xlsx` until you change the option. The
node shows **Getting file…** while the copy runs. If you change a source's
saved filename, fetch it again before running only a downstream table asset.

**Save a report copy** creates an independent copy of the selected report,
including its current settings and SQL.

## API Source and JSON Table

1. Choose **Add node → Sources → API Source**. Enter a single-page HTTPS
   endpoint and optional query parameters. Use string values such as
   `{"account":"{{ run.variant }}","endDate":"{{ reporting_period.calendar_end:YYYY-MM-DD }}"}`.
   Keep secrets out of the URL and parameters. Review the [authentication setup](PACKAGING.md#api-imports)
   and the permissions on the Sources folder before running shared reports.
2. Run the source for the selected period and variant. This saves the complete
   response as `<source name>.json`, including data you leave out of tables.
3. Add **Extraction → JSON Table** and choose the source. **Rows location**
   accepts a path like `data.accounts` or `$` for one root object. Leave it
   blank for automatic selection. Each node has its own DuckDB destination.
4. Add another JSON Table for a different view. For example, you can keep one
   row per account in one table and expand holdings into rows in another.

| Setting | Accounts | Holdings |
| --- | --- | --- |
| Rows location | `accounts` | `accounts` |
| Fields and types | `{}` | `{"id":"VARCHAR","ticker":{"path":["holdings","symbol"]}}` |
| Array path to expand | `[]` | `["holdings"]` |

Use **Preview saved snapshot** to check the revision, row counts, column names
and estimated repeated data. Preview and table-only runs never call the API.
Rerun the source to refresh it. If your table repeats an account balance for
each holding, sum balances from Accounts to avoid double counting.

Connect either table to SQL or an Excel report. See the [configuration example
and limits](REPORTS.md#api-source-and-json-table).

## Import email table

Run **Outlook Mail** first for the selected period and variant. Add **Import
email table**, choose that Mail node and click **Preview tables**. The picker
shows header names, row counts and a few sample rows from the saved HTML.
It works offline for both Automatic and Manual MSG sources. Each node imports
one table, so connect another node to the same email for a second table.

Selecting a table fills in **Required headers**. You can also enter them
manually, one per line. Use stable headers that identify the table even if
the sender adds a banner or changes the column order. Matching ignores case
and extra whitespace. Period expressions work in header names.

**Header rows** defaults to automatic detection. For grouped headings, set
**From** and **To** or open **Choose header rows** in a table preview and
select the first and last row. The picker shows the first eight source rows.
Use the number fields for later rows. Rows start at 1 and both ends are included.
Choosing rows 1 through 2 joins a merged `Header A` above `col1` and `col2`
into `Header A_col1` and `Header A_col2`. Blank labels are skipped and a
vertically merged label appears once. Check the updated preview, then click
**Select** to use those names. Use the same row twice for a single header.

When quoted replies repeat the same headers, choose a **Matching occurrence** starting
at 1 among matches. Leaving this blank requires exactly one match.

By default the node imports just the required headers in the order entered.
Customize the output columns to select a different subset, rename or reorder
them and set types. HTML values default to text and empty cells become null.
The destination is a DuckDB table such as `inputs.sales`, with an inspection
workbook in `inputs`. Missing HTML or an ambiguous match fails this import
without using an attachment fallback.

## Outlook Mail and Outlook Attachment sources

Choose **Add node → Outlook Mail**. Enter a folder in the default Classic Outlook
account and a subject. Use **+ Add subject** for alternative subject lines. Workbench
takes the newest email matching any of them. **Exact match** is on by default and
compares the complete subject including capitalization. Clear it to find text
anywhere in the subject, ignoring capitalization. **Search options** can narrow
matches to one sender email address.

**From** and **To** include the whole local day. Leave either blank to skip that
limit. Enter a date such as `2026-11-01` or use a workbook period expression.
To find October's report when it arrives in November, select October and enter
`{{ (reporting_period + 1M).calendar_start:YYYY-MM-DD }}` in **From** and
`{{ (reporting_period + 1M).calendar_end:YYYY-MM-DD }}` in **To**. The window
moves with the selected report period on reruns.

### Choose the source for a period

**Automatic** uses the signed-in Classic Outlook profile on Windows.
Workbench reads the selected message directly. It never asks Outlook to export
an MSG. This mode still requires permission to read the message and save its
requested attachments.

For a period outside the Outlook cache, select the report period and variant,
then choose **Manual MSG** on the Mail node. Copy your existing MSG into the
displayed Sources folder and enter just its filename, for example
`July close.msg`. The folder can be on a network share. Save the report.
This override belongs to that report, location, Mail node, period and variant.
Switching back to **Automatic** removes only the displayed override.
A manual-only report needs no search subject. Supply one before running a
period that needs an automatic search.

In **Automatic** mode, use **When no email is found** to choose what happens
if the search finishes with zero matches.

- **Continue with attachment fallbacks** (default) shows an amber **No match**
  on Mail. Each selected attachment checks its own fallback file. A missing
  or unusable file fails only that attachment.
- **Fail the mail node** fails Mail and skips all dependent attachments,
  even if they have fallback files.

Select **Manual MSG** for that period to supply the message yourself.
Access errors and timeouts always fail Mail.

### Run and refresh

Connect an **Outlook Attachment** node for each file you need. Enter the original
attachment filename. Leave **Saved filename** blank to keep that name, or enter
a new name with the same extension. Both fields support reporting-period dates
and `{{ run.variant }}`. For example, saving `Sales.xlsx` as
`{{ run.variant }} - Sales.xlsx` produces `UK - Sales.xlsx` for variant `UK`.
When the usual revision path exceeds Windows limits, Workbench uses a shorter
folder under Sources and keeps the saved filename. If the path still exceeds
the limit, enter a shorter **Saved filename** or choose a shorter output root.

The Mail node captures the files
requested by its connected nodes, including when you run Mail by itself.
The Attachment nodes validate and publish their own files independently.
A missing or duplicate filename only blocks that branch. Connect an Excel
attachment to **Import workbook data** to use it as a workbook.

Run the report or use **Run this asset**. A verified capture can be reused
regardless of age. To look for a newer message, choose **Refresh from Outlook**.
For a manual override, **Reread MSG** reads the file again. Either button runs
only the selected Mail node once. Run its attachment nodes again to publish
the new files. A normal full run will reuse the refreshed capture.

In **Assets**, a message titled *RE: Sales close* has separate downloads for
`RE - Sales close.json` and `RE - Sales close.html`. A message without
HTML still produces metadata and can supply attachments. Workbench does not
render the HTML or extract tables. **Retrieved from** in Assets and Run Activity
identifies the original source and flags cached reuse. Earlier registered MSG
files remain accessible under the usual run history rules.

### When a run cannot retrieve a file

- **No matching email** means the automatic search completed. Check the folder,
  subject and date range. With **Continue with attachment fallbacks** selected,
  an attachment can use a fallback filename in Sources or a full UNC path.
- **Access denied or timed out** means the search or capture failed. Check
  Outlook permissions and connectivity. A failed refresh preserves the
  previous publication and blocks attachment reuse until Mail succeeds.
- **Invalid manual MSG** means the selected file could not be read. Check
  its filename, format and permissions. Manual mode never searches Outlook
  or uses an attachment fallback.
- **Missing or corrupt saved content** requires a refresh. If the original
  message is no longer available in Outlook, select a manually saved MSG.
- **Publication failure** can indicate a locked destination or insufficient
  write access. Check the reported folder and close any locked files.

## Shared report folders

Open **Report folders** in the sidebar, enter an existing network directory such
as `\\server\TeamReports`, and choose **Shared** as the default. The directory
contains report subfolders, each with its own `defs.yaml`, SQL, and template.
Use **Create report** to start a report there, **Save a report copy** to copy a
local example, or place existing report bundles there.
The same report name can exist in both locations; sidebar labels show which copy
you are opening. These preferences belong to each analyst's sandbox.

You can also set the shared default at launch on Windows:

```powershell
uv run python -m report_workbench --workspace "$env:LOCALAPPDATA\ReportWorkbench" --shared-reports "\\server\TeamReports"
```

**Save shared report** updates the opened shared bundle directly. **Save local
copy** copies the current draft, including unsaved SQL and settings, into the
analyst's sandbox. The copy dialog also lets you choose the destination folder.
No approval or publishing workflow is included yet. If another analyst changes
the report after you open it, Save rejects the stale edit and keeps your draft.
Reload the latest version or save your draft as a local copy to continue.

Read-only shared reports can be opened, copied, and run when unchanged. Editing
them requires a writable destination. If the share is unavailable, a warning
appears and local reports remain available; the shared preference is retained.
Folder settings require an accessible existing directory when you change them.

Each run first snapshots its configuration, SQL, and template into
`execution/snapshots/<key>/report`. External dbt projects and templates are copied into
that snapshot, including installed dbt packages; external source workbooks remain
references to their original locations and must stay accessible. Later edits to the shared bundle do not
change the running snapshot. Working databases stay in the sandbox under
`workspaces/<report-id>/<period>` (or `workspaces/shared/<report-id>/<period>`).
Generated files default to `output/<report-id>/<period>/<stage>`; shared reports
use `output/shared/<report-id>/<period>/<stage>`. The output root and layout can
be changed in folder settings, including destinations outside the sandbox.
Runs and downloads are filtered by both report name and location.

## Execution settings

Open **Execution settings** in the sidebar to save limits for this workspace.
Enter a whole number from 1 to 8 for each field. The defaults are 3 concurrent
runs and 1 concurrent Outlook operation. Saving leaves report drafts and
folder settings untouched.

Each new batch records both limits. **Resume batch** keeps the original
values. **Retry failed** creates a new batch with the current settings.
Variants of one report and period can run together. Set **Maximum concurrent runs**
to 1 to run them sequentially. A batch finishes each report before starting
the next. Shared mail is prepared once before parallel variants start.
**Maximum concurrent Outlook operations** limits live searches and captures
across workers in this workspace. With the default of 1, a variant can
process data while another uses Outlook. Waiting variants keep their run
slots and can be canceled from batch history. Cached mail and manual MSG
files do not use Outlook slots.

In **Report batches**, the run slot count includes shared preparation and
variants waiting for Outlook. Preparation appears separately from the total
number of requested runs. **Waiting for Outlook** means the worker already
has a run slot. **Waiting for a run slot** means the variant has not started.
When a batch pauses, active launches keep their reservations until reconciled.
The counts use the limits saved with that batch.

## Report variants

On the **Workflow** tab, open **Configure variants**. Enter a key and click
**Add variant** for each key you want. Use the **×** on a key's box to remove
it from the list, then save the report. An empty list runs once per period.
Choose the reporting period separately from **Variant**. The default
**All variants** queues one run per key and opens **Run history**. Choose
an individual key to run one combination or work with per-variant assets.

For a report with at least two variants, enable **Share across variants**
on a source or transformation. Confirm the connected changes and look for
the **Shared** badge. A shared-only selection needs no variant. Leave
**Refresh shared assets** off to reuse verified results. Turn it on when
an upstream file, mailbox or API has changed outside Workbench. See
[sharing and refresh](REPORTS.md#share-work-across-variants).

When **All variants** is selected, use **View variant** to inspect a
particular variant's current asset statuses and files. Run history shows
the period and variant for each run. Batch history shows shared preparation
separately from the variant count. **Shared assets reused** means no shared
run was needed. Canceling preparation blocks all variants of that report.
Use **View shared run** to inspect a completed preparation.
If preparation fails, the shared error appears once and affected rows show
**Blocked by shared assets**. **Retry failed** opens a review containing
only failed and blocked combinations.

## Output folders and report periods

Folder settings has an optional **Output folder** and **Folder layout**. Leave
the folder blank for `<sandbox>/output`. The default layout is
`{report}/{period}/{stage}`; each placeholder must appear exactly once as a full
directory segment. For example, `{period}/{report}/{stage}` groups reports by
period instead. Literal segments such as `exports/` are allowed. The preview is
validated by the same resolver as execution; it does not create directories.

On an open report, **Report settings** overrides the output folder, folder
layout, or both for that report. Leave a field blank to inherit the app setting.
The preview lists the four generated folders for the selected period and variant. Apply the
changes to the draft, then save the report. Overrides on shared reports apply
to everyone running that definition, so use a path accessible to each runner.
Earlier runs keep their registered file paths.

### Publication settings

Open **Report settings** to choose defaults for all Excel nodes. Select a node
to override a choice or choose **Inherit** to use the displayed default again.
Apply changes to the draft and save the report.

- **Generate a partial workbook** uses the successful connected inputs even if
  a different branch fails. **Strict** requires all connected tables.
- **Missing template values** controls what happens to missing expressions and
  loops. Preserve their text by default, leave blanks or fail the report.
- **Complete workbooks only** is the default delivery policy. **Include partial
  workbooks** also copies the separate `.partial.xlsx` file to the delivery
  folder. A partial file can contain unresolved text and incomplete figures.

In **Run Activity**, expand the workbook to see which inputs were used or
reused, why others were omitted, and the first 30 template diagnostics. The run
still shows failures for upstream nodes. **Assets** keeps the last complete
workbook and latest partial workbook available separately. Rebuild changed or
failed inputs before rerunning just the report to produce a complete workbook.

On an **Excel Report** node, **Output filename** accepts expressions such as
`Sales_{{ reporting_period.business_end:YYYY-MM-DD }}.xlsx`. The preview shows
the generated path for the selected period. Delivery uses the same filename.

On an **Excel Report** node, **Delivery folder** optionally copies the finished
workbook after the app generates it. Enter a local folder or a network path,
for example `\\server\Finance\Sales\{period}`. The `Sales` folder must exist, and
the app creates the period folder if needed. Variant runs get their own
`<key>` subdirectory. The copy uses the node's **Output
filename**. A mapped drive such as `N:\Accounts` also works if the Workbench
process can see the mapping. Workbench accepts network aliases when Windows
can verify the referral or identify both addresses as the same folder.
Run Activity shows the resolved destination.
If delivery fails, find the generated workbook and **Retry delivery**
in **Run Activity**. An older run can only be retried while its saved workbook
still matches the original.
Windows-invalid names, traversal, redirects, and protected-path overlaps are
rejected. Settings apply to all reports in this sandbox and cannot change while
a run is preparing, active, or awaiting confirmation.
Use an empty destination or folders already owned by this sandbox. A small
`.wb-owner` marker prevents another analyst's sandbox from claiming the same
generated folders. Existing unregistered workbooks are protected from overwrite.

The output preview pairs each workflow stage with its folder. The `{stage}`
placeholder uses `sources` for Sources, `inputs` for Extraction, `processed` for
Processing and `reports` for Reports. Extraction and Processing folders hold
Excel copies of tables for inspection.
Report output filenames remain configured on report nodes; source copy names
follow each Workbook source node's saved filename option. Assets shows the latest
published file for each output, even if a layout change left files in several
roots. A selected historical run shows its own registered files. Missing files
are marked unavailable; download identifiers cannot browse arbitrary folders.
In Windows Workbench, click the filename to open the workbook in its associated
desktop app. If the report was delivered, the filename opens that run's delivery
copy. Use **Download** to save a copy of the generated workbook.
For each general output, Workbench keeps the latest successful publication.
Earlier runs retain the original filename and path. When an output is replaced,
the old download becomes unavailable even if the filename and contents are
identical. Changing the folder layout does not delete the files at the old root.
Outlook attachments retain their separate revision files.

New publications include a SHA-256 checksum. A missing or changed file appears
as unavailable. Rerun its producing node to recreate it. Workbench also checks
a delivered workbook against its delivery receipt before opening it. Older
registrations without checksums retain path and ownership checks.

If writing files or registering them fails, Workbench restores the previous
files for that asset and reports the failure. Allow space in the destination
for a temporary backup during replacement. If Windows prevents restoration,
the error identifies the retained backup. Workbook delivery is a separate step
after publication and can be retried independently.

Changing settings does not move old files. The old `resources` layout and links
remain readable. Extraction-only reruns reuse the latest fetched source copy for
the same report/location/period, including copies under an earlier layout. SQL
and report reruns reuse the existing working database. Fetch the source explicitly
to refresh its copy from the original workbook.

Single and batch runs default to the last completed period on your local
calendar. On December 30, 2026, daily reports default to `2026-12-29`,
monthly reports to `2026-11`, quarterly reports to `2026-Q3`, and annual
reports to `2025`. Q4 and the full 2026 year become the defaults on January 1, 2027.

You can still choose the current period. Annual runs are available from 2025
and other periods from January 2026. If you choose a period manually, changing
the period type uses that selection's start date when available. For example,
July 2026 maps to `2026-Q3`, `2026-07-01`, or `2026`.

The reporting period labels the output folders and sets the SQL bounds.
Daily reports use `YYYY-MM-DD`, monthly reports use `YYYY-MM`, quarterly
reports use `YYYY-Qn`, and annual reports use `YYYY`. The
`partition_start` and `partition_end` variables represent inclusive and
exclusive bounds. For example, `2026-Q4` selects
`[2026-10-01, 2027-01-01)`. A dbt model can use the same filter for any
period type.

```sql
where transaction_date >= cast('{{ var("partition_start") }}' as date)
  and transaction_date < cast('{{ var("partition_end") }}' as date)
```

Use a SQL transform to filter by period. The source tables
must contain all required months; folder naming does not aggregate data.

## Workflow canvas

**Add node** groups actions by stage. The canvas shows a heading and node
count for each stage in use.

| Stage | Purpose | Actions |
| --- | --- | --- |
| Sources | Save a file or message for reuse | Workbook source, Outlook Mail, Outlook Attachment, API Source, source add-ons |
| Extraction | Read rows or values into a table | Import workbook data, Import email table, JSON Table |
| Processing | Apply business logic | Transform with SQL, processing add-ons |
| Reports | Create a deliverable | Build Excel report |

For example, add one **Workbook source** and connect two **Import workbook data**
nodes to read different sheets from the same copy. Similarly, one **API Source**
can feed several **JSON Table** nodes.
**Inputs** in a node's settings lists the upstream assets available to that node.

The card shows the asset name, type, output or mail folder, and run status.
For workbook imports, **Excel table** and **Excel values** distinguish table
extraction from individual lookups. Select the dotted entry under a card to
open its [SQL asset checks](REPORTS.md#sql-asset-checks).
For the last full report attempt, open the
[offline check summary](REPORTS.md#offline-check-summary) in a text editor.
Look for `monitoring/latest_asset_checks.json` alongside the report stages.

Write the comparison using each table's `schema.table` destination. **Detected
dependencies** updates as you edit the SQL. The dotted lines show the extra
tables read by the checks on this asset. Editing the SQL leaves the transform's
connections and run selection unchanged. **Compare with** on a SQL starter
only fills in the initial query. To change the comparison, edit the query.

**Arrange nodes** places dependencies from left to right. A stage can use
several columns, for example when one SQL model reads another. A table can
feed a report directly. Dotted dividers separate the stages on the canvas.
Stages do not change which assets run.

Drag empty canvas space to pan. The magnifying glasses at the top right of
the canvas zoom from 40% to 200% in steps of 10 percentage points.
Click the percentage to return
to 100% and the starting position. Panning and zooming leave saved node
positions and the run selection unchanged.

Drag a card to switch to manual placement. Adding another node keeps the
existing positions. Save to retain them when you reopen the report. If stages
overlap or appear out of order, the dividers disappear and the headings
still show totals.
Choose **Arrange nodes** to return to automatic placement.

## Editing and running a report

- Choose a report and month (the example has October and November 2026 data).
- Select a node to edit its settings. **Transform with SQL** nodes include a
  model editor. Workbook paths may point to local files or mounted shares
  accessible to the analyst.
- In an **Import workbook data** node, Workbook source and Worksheet share a
  row when there is room; a direct Workbook path stays full width. Choose **Table** or
  [Individual values](INGESTION.md#fetching-individual-values) under
  **What to extract**. For individual values, add one anchor per column.
  An optional alias replaces the anchor as the header. Each **Options**
  disclosure controls offsets, range, occurrence and data type for one
  value. Use the first, last or numbered match for repeated labels.
  Count left to right across each row, starting at 1.
  For tables, open **How to extract** to choose **Excel Table**,
  **Column headers** or **Exact column layout**.
  New reports start with Column headers. The group remains
  collapsible, and its summary shows
  the selected header count. When open, the header editor grows to show its
  configured list and uses available Configuration height. Optional **Column
  type overrides** are under **Advanced settings**. For header or layout
  searches, open **Table selection** when several tables match. Use **Search
  within** to restrict the search to a range such as `E3:G500`. Include all
  data rows and any stop marker. **Matching occurrence** selects a block by
  position in that area, starting at 1 and counting top to bottom, then left
  to right on the same row. Reordering tables can change the result. Leave
  both fields empty to require a unique match across the sheet. See
  [repeated tables](INGESTION.md#choosing-between-repeated-tables).
  Open **Body rules** to set **After blank rows** and its count
  (two by default). **Stop before marker** excludes the marker row;
  **Stop at marker** imports it. Enter the
  marker text and select an `@header` under **Search in selected column**. The
  reader checks whole cells in that column below the header through the
  end of the search area. Excel Tables retain their authored bounds and
  do not use marker rules.
- In a **Transform with SQL** node, edit **Model SQL** directly. **Advanced
  settings** contains the model name and dbt project folder for reports that
  use custom names or projects. A new SQL node uses its asset name as the model
  name and the report's `dbt/` folder by default. Saving the first SQL node
  creates the default dbt project files alongside the report configuration.
  Its starter SQL reads the first configured workbook import and runs after
  that asset. Choose another asset name if it would reuse an existing model
  name. Custom dbt folders need their own `dbt_project.yml` and `profiles.yml`.
  SQL in an external project is edited in that project rather than in the panel.
- Under **Expected output**, choose **Single row** for a SQL lookup or total.
  The transform fails on zero or multiple matches. Use **Table** for lists.
- In a **Report** node, connect tables using **Inputs** or draw connections on
  the canvas. Expand **Available tables** and find the asset by its workbook
  reference, such as `data.summary`. Its DuckDB destination appears underneath.
  Copy `{% for row in data.summary %}` even before the first run. Use
  `{{ row.region }}` inside the loop and close it with `{% endfor %}`.
  For a single row, copy a field such as `{{ data.totals.total_sales }}`.
  When renaming a connected asset, check the listed reports and update their
  workbook references manually. Run the producer to discover columns
  when they are unavailable from settings. Previously discovered fields
  describe the last successful run for that selection.
- **Missing template values** defaults to **Preserve template text**. Choose
  **Leave blank** or **Fail report** as needed. See [publication settings](#publication-settings).
  Move existing report queries into SQL transforms
  using the [migration guide](WORKBENCH-MIGRATION.md#excel-bindings).
- Select a node and choose **Rename** to change its asset name after creation.
  Source links and step dependencies follow the new name. Its workbook filename,
  destination table, SQL model name, and report output filename stay as configured.
  Existing run history keeps the old asset name; run the renamed asset to publish
  a result under its new identity. Existing Workbook source nodes retain their previous
  saved-copy filename when renamed.
- Save validates with the existing ReportComponent before replacing configuration.
  Invalid dependencies and cycles leave the saved report intact. Node positions
  are saved separately from report configuration. Source connections edit the
  extraction step's `source` reference.
- Run saves a changed draft, then executes the entire report for that month
  through the private Dagster API. Select a node and choose Run this asset to
  materialize only that asset using existing upstream data. Cancel run remains
  available above the lower panel tabs for the active run. In batch history,
  choose **Cancel run** on a variant's row to stop only that launch. Other
  variants continue. **Run Activity** shows progress, errors and published files.
- After a failure, choose **View run errors** above the canvas to open
  **Run Activity**. Each error shows what went wrong and a suggested fix when
  available. Expand **skipped steps** to see which steps did not run.
  **View diagnostics** opens the technical details and raw process output.
- Choose **Open node** to review the failure alongside the node's settings.
  This action is available in Workflow when the error still applies to the
  saved version and there are no unsaved edits. A successful rerun clears the
  error for that node. Running other nodes leaves it in place. Selecting an
  older run still shows its original errors in **Run Activity**.
- When an error identifies a setting, **Open node** expands the
  relevant section and focuses the highlighted field. For individual values,
  it opens the affected row's options if needed. Use **Go to field** in the
  settings panel to return to the field. If the error identifies only a row
  or a column layout, the whole group is highlighted. Other errors open the
  node summary. Editing the report clears the field highlight.
- A workbook error can point to a worksheet and cell, such as **Sales!B6**.
  For an import, check that cell and the column type override. For a template,
  compare the expression in that cell with **Available tables** and check that
  the input is connected. The error card omits the original cell value.
- API import errors distinguish connection problems from invalid responses.
  Wait before retrying a rate-limited request. For a response that arrived but
  could not be extracted, review **Rows location** or **Fields and types** on
  the JSON Table. Email imports can point to a missing attachment, a specific
  column mapping, or a matching occurrence when several tables match.
- A failed delivery appears as a warning alongside the generated workbook.
  Check the destination before choosing **Retry delivery**. A successful
  retry clears the warning without running the report again.
- If a request fails validation for the report period or variant, choose
  **Go to report period** or **Go to variant** to review the current selection.
- To run several nodes together, choose a period and, if applicable, one variant.
  Clicking a node shows the **Ctrl + click** tip below the canvas.
  Hold **Ctrl** (Cmd on Mac) and click each node to add or remove it. Selected
  nodes are highlighted and the button shows how many will run. With a keyboard,
  Tab to a node and press **Space** to toggle it. Click the node title or press
  **Enter** to open Settings. **Clear** removes the whole selection.
  **Run selected (N)** saves the draft and starts one run for exactly those nodes.
  If a required input is missing, review **Add missing nodes** and click
  **Run selected** again to confirm. You can also change or clear the selection.
  Run Activity shows each selected node and the inputs it reused or could not use.
  See [Run selected](REPORTS.md#run-selected) for an example.
- To run several reports with the same period type, open **Reports** in the sidebar.
  Search by report name or ID, or filter by **Local** or **Shared**. Check the
  reports you need or choose **Select visible**. Selected reports stay checked
  when hidden by a filter. Choose the period, review the names and locations,
  and start the batch. Save a selected report's draft before submitting.
- **Run history** shows [occupied slots and waits](#execution-settings).
  Reports run one at a time. Variants of the same report can overlap. A
  failed variant leaves the others eligible to run. **View run** opens
  details and published workbooks. **Retry failed** opens a review with
  failed, interrupted and blocked rows. Successful and canceled variants
  stay out of the retry. Closing the browser leaves the batch running.
  After an application restart, choose **Resume batch** to continue waiting work.
- Assets shows the same nodes as produced files, with materialization status for
  the selected month. Runs shows persistent launch history and downloadable
  generated workbooks. A dependency link does not automatically select data or
  rewrite SQL.
- Duplicate a report to experiment with a separate configuration bundle.
- Drag the divider between the canvas and settings to change their widths. Drag
  the divider below the canvas to extend it downward; the page scrolls when it
  extends past the window. Drag the divider below Run Activity to resize that
  panel independently. The canvas drawing still extends to fit its nodes; scroll
  inside a short canvas to reach nodes outside its visible area. Configuration
  grows with a taller canvas instead of stopping at 650 px; its fields scroll
  inside when the canvas is short. On narrow screens, Configuration uses page
  height below the canvas. Run Activity and Diagnostics each scroll within the
  lower panel.
  Sizes are remembered in this browser and do not change report configuration.
  Focus a divider and use the arrow keys for keyboard adjustment; Home selects
  its minimum size and End selects its maximum, or extends the canvas by 1000 px.
  Double-click resets that divider. On narrow screens, canvas and settings stack
  vertically. Hiding Run Activity removes its height control; showing it again
  restores the saved height.

Closing the browser does not stop the application. Exiting the console stops its
owned Dagster services and workers; reopening reconciles stopped native runs.
Completed files
and history persist. There are no schedules, automatic retries, cross-report
dependencies, authentication, or background Windows services in this prototype.
The server binds only to loopback and is intended for a trusted local analyst.

## Frontend development

The Angular app lives in `frontend/src`. Its standalone components own the
workflow canvas, report and node editors, batch review, run activity, and
folder dialogs. `frontend/src/lib` contains the report and batch actions,
graph and validation logic, and the FastAPI request helpers.

Use Node.js 20 (20.11.1 or later) and npm from the repository root.

```powershell
npm ci --prefix frontend
npm run build --prefix frontend
```

Angular CLI builds the app in `frontend/dist/workbench/browser`. The build
script stages that output in `src/report_workbench/ui_static` with the
pinned Swagger assets and license files. The normal Workbench launcher
serves the staged Angular bundle. Rebuild it after changing frontend source.

For live reload, run the Python launcher on port 8765 and
`npm run dev --prefix frontend` in separate terminals. Open the Angular
development server at [127.0.0.1:4200](http://127.0.0.1:4200). It proxies
API and file requests to Python.

## Verification

```bash
uv run python -m unittest tests.api.test_api tests.api.test_api_runtime tests.runtime.test_ui tests.reports.test_report_library -v
npm test --prefix frontend
```

The Python checks use real report copies, Dagster runs, dbt, DuckDB, and reopened
Excel output. API tests use FastAPI's in-process TestClient; runtime tests also
start real loopback Uvicorn/Dagster services to check readiness, duplicate launches,
selection, cancellation and owner-crash recovery on Windows.
Frontend tests rebuild the
actual Angular bundle, then exercise it in jsdom. They cover node editing, JSON
drafts, dependencies, dragging, run status, history, theme persistence, and pure
graph/theme rules without requiring a browser or local socket. Shared-folder
checks use separate temporary directories and analyst sandboxes, including
conflicting saves and real execution after the source template/SQL change.
Windows UNC paths, SMB locking, and share permissions still need verification
with a real test share. Local checks run on Windows.
