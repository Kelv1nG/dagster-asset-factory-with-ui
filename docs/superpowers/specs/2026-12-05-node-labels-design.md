# Workflow Node Labels

## Intent

Make workflow nodes easier to identify by what they do, while leaving the
user-entered asset name and the existing output-folder structure unchanged.
Importing workbook data and transforming it with SQL both belong to the
Processing category.

## Chosen labels

| Node type | Add-menu and detail label | Canvas category |
| --- | --- | --- |
| `source` | Workbook source | Sources |
| `excel_table` | Import workbook data | Processing |
| `dbt_table` | Transform with SQL | Processing |
| `excel_report` | Build Excel report | Reports |

The node's entered name, such as `raw` or `summary`, remains its asset name,
identifier, and main canvas heading. The canvas shows the category above it.
The Add node menu, name dialog, inspector, and Assets view use the descriptive
type labels. The canvas legend names the four icon colors Source, Import, SQL,
and Report.

For a workbook source with an unambiguous UNC path (`\\server\share`,
`//server/share`, or the extended `\\?\UNC\server\share` form), show a second
**Network** tag next to Sources. Local Windows device paths such as `\\?\C:\`
must not be tagged Network. Do not infer Local from other paths: a drive
letter may be mapped to a network share. Associate visible tags with the
node button for screen readers. The tag is presentation only and follows
path edits. No report YAML, backend
models, execution behavior, asset names, or `sources`/`inputs`/`processed`/
`reports` output directories change.

Update the new-report starter wording to use the new labels. Tests verify
labels, categories, network detection, and unchanged custom names.
