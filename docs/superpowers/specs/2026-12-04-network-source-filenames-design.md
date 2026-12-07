# Network source filenames

## Intent

An analyst fetching a workbook from a network or local path should be able to keep
its original filename or choose the filename of the published copy. The source
asset name remains its identity in the graph, independent of the copy's name.
While the fetch runs, its node says that it is getting the file.

## Behavior

- New workbook source nodes default to **Keep original filename**.
- **Use custom filename** accepts one Windows-safe `.xlsx` basename. It cannot
  include a directory. The settings panel previews what name will be used.
- Existing report sources with no filename setting retain their existing
  `<asset name>.xlsx` output. The editor represents that value as a custom name,
  allowing the analyst to switch to the original filename explicitly.
- A fetch publishes an atomic copy under the selected output name. Extraction
  continues to use the latest successful fetch for the selected report period.
- An extraction does not reuse a prior copy after the configured filename changes;
  the analyst must fetch that source again.
- Duplicate output filenames in one report period, including case-only variants
  and direct-path snapshots, fail validation before any copy.
- Published files are associated with their source asset identity, rather than
  inferred from the asset's name.

## Approaches

- **Selected:** Store a source filename mode and optional custom filename in
  report configuration. Resolve the published name at execution and use the
  existing artifact receipts to find it. This preserves prior reports.
- Rename all existing source outputs to the original basename. This would
  change saved reports on their next run and invalidate existing expectations.
- Keep the asset-derived copy and change only the download name. That would
  leave files in the output folder named after the asset, contrary to the request.

## Constraints

Use the existing `.xlsx` source format and output layout validation. Preserve
original workbooks and atomic publication. The UI and Python backend must agree
on the saved source settings and show the actual published file.
