# Create a report from the UI

## Intent

Analysts need **Create report** to start an independent workflow. **Save a report copy** continues to copy the selected report and its edits.

## Approaches

- A blank canvas would require Dagster and the editor to accept zero processing steps. The user chose a starter workflow instead.
- A runnable example would bundle sample Excel files. The existing monthly sales report already fills that role.
- **Approved:** create a small workflow with a workbook source, an Excel table extraction, and an Excel report. Its workbook, table, and template fields are placeholders for the analyst's own files. This keeps a new report independent of the selected report.

## Behavior

- The sidebar gets a **Create report** button. Its dialog asks for a unique report ID and Local or Shared destination, using the configured default destination.
- The backend creates a new report folder with valid `defs.yaml` and a three-node starter: `workbook` → `raw` → `report`. The source uses `source.xlsx`; the extraction uses sheet `Sheet1`, table `Table1`, and target `inputs.data`; the report uses `template.xlsx` and an output filename based on the report ID. No sample files are copied. The UI tells the analyst to set the source, table, and template before running.
- Creation uses a separate typed FastAPI endpoint. It checks the ID and destination, validates the configuration, creates the folder exclusively, writes `defs.yaml` last, and removes an incomplete folder on failure. A duplicate name in the same destination is rejected. The existing copy endpoint and behavior remain intact.
- Creating a report switches the editor to it and refreshes the report list. If the current report has unsaved edits, the UI asks before leaving it. A canceled switch creates nothing.

## Checks

Test the created folder and configuration through the API, name/location conflicts, failure cleanup, the UI create flow and copy regression, then run the Python and frontend suites. Update the UI guide.
