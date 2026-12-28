"""Public explanations for typed database and workbook writer failures."""

from zipfile import BadZipFile

import duckdb
from excel_template_writer.diagnostics import (
    DiagnosticCode as Code,
)
from excel_template_writer.diagnostics import (
    DiagnosticSeverity,
    SourceLocation,
    TemplateCompilationError,
    TemplateError,
)

from report_workbench.domain.issues import WorkbenchIssue


def _template_issue(error: TemplateError) -> WorkbenchIssue:
    # Writer messages and context paths can include expressions and source data.
    diagnostic = next(
        (d for d in error.diagnostics if d.severity == DiagnosticSeverity.ERROR), None
    )
    code = diagnostic.code if diagnostic else None
    location = diagnostic.location if diagnostic else None
    context: dict[str, str | int | list[str]] = {}
    where = ""
    if isinstance(location, SourceLocation) and location.sheet and location.cell:
        context.update(sheet=location.sheet, cell=location.cell)
        where = f" at {location.sheet}!{location.cell}"

    if code == Code.MISSING_VALUE:
        key, title, message, suggestion = (
            "missing_value",
            "Missing template value",
            "A workbook reference could not be resolved",
            "Check the asset and field names in Available tables and confirm the input is connected for this period.",
        )
    elif code in {Code.COLLECTION_IN_SCALAR_CELL, Code.EXPECTED_COLLECTION}:
        key, title, message, suggestion = (
            "shape",
            "Table and single value mixed up",
            "The template expects a different input shape",
            "Use a loop for a table or reference a single-row field directly. Copy the example from Available tables.",
        )
    elif code in {
        Code.LAYOUT_COLLISION,
        Code.OVERLAPPING_ROW_SHIFTS,
        Code.MERGE_CROSSES_BLOCK_BOUNDARY,
    }:
        key, title, message, suggestion = (
            "layout",
            "Workbook layout conflict",
            "The template cannot expand a repeating block",
            "Separate overlapping blocks and keep merged cells inside a single block.",
        )
    elif code in {
        Code.XLSX_GRID_LIMIT_EXCEEDED,
        Code.CELL_TEXT_LIMIT_EXCEEDED,
        Code.RENDER_RESOURCE_LIMIT_EXCEEDED,
        Code.CONTEXT_RESOURCE_LIMIT_EXCEEDED,
    }:
        key, title, message, suggestion = (
            "limit",
            "Workbook too large",
            "The output exceeds a workbook limit",
            "Reduce the number of rows or columns, or shorten long text values before rendering.",
        )
    elif code == Code.DIVISION_BY_ZERO:
        key, title, message, suggestion = (
            "division_by_zero",
            "Division by zero",
            "A template calculation divides by zero",
            "Check the denominator and handle zero values in the input query or template.",
        )
    elif code == Code.UNSUPPORTED_WORKBOOK_FORMAT:
        key, title, message, suggestion = (
            "format",
            "Unsupported template format",
            "The template is not a supported Excel workbook",
            "Save the template as a readable .xlsx file and check the template path.",
        )
    elif isinstance(error, TemplateCompilationError):
        key, title, message, suggestion = (
            "syntax",
            "Invalid template",
            "The workbook template could not be compiled",
            "Check the expression syntax, matching block markers and worksheet layout in Excel.",
        )
    else:
        key, title, message, suggestion = (
            "render",
            "Workbook could not be rendered",
            "The template could not use the supplied inputs",
            "Check the workbook expressions and input types. Open Diagnostics for the writer error code.",
        )
    return WorkbenchIssue(
        f"template.{key}", title, f"{message}{where}.", suggestion, context=context
    )


def worker_issue(error: BaseException) -> WorkbenchIssue | None:
    if isinstance(error, TemplateError):
        return _template_issue(error)
    if isinstance(error, BadZipFile):
        return WorkbenchIssue(
            "file.invalid_archive",
            "Unreadable file",
            "A required file is damaged or in an unexpected format.",
            "Open the original file, save a fresh copy in the expected format and rerun the step.",
        )
    if isinstance(error, duckdb.CatalogException):
        return WorkbenchIssue(
            "sql.catalog",
            "Database object unavailable",
            "DuckDB could not resolve a table, schema or other database object.",
            "Check the SQL names against the destination tables and rerun the upstream steps for this period.",
        )
    if isinstance(error, duckdb.BinderException):
        return WorkbenchIssue(
            "sql.binding",
            "SQL reference could not be resolved",
            "A column, expression or function does not match the available inputs.",
            "Check column names, aliases and argument types in the model SQL.",
            field_path="sql",
        )
    if isinstance(error, duckdb.ParserException):
        return WorkbenchIssue(
            "sql.syntax",
            "Invalid SQL",
            "DuckDB could not parse the statement.",
            "Check commas, quotes and parentheses in the model SQL.",
            field_path="sql",
        )
    if isinstance(error, duckdb.ConversionException):
        return WorkbenchIssue(
            "sql.conversion",
            "Database conversion failed",
            "A value could not be converted to the required type.",
            "Check the source column types and any casts in the SQL.",
        )
    if isinstance(error, duckdb.IOException):
        return WorkbenchIssue(
            "sql.io",
            "Database file unavailable",
            "DuckDB could not read or write a required file.",
            "Close other processes using the database and check folder access and free space.",
        )
    # Import the dbt plugin only for actual Dagster failures.
    from dagster import Failure

    if isinstance(error, Failure):
        from dagster_dbt.errors import DagsterDbtCliRuntimeError

        if isinstance(error, DagsterDbtCliRuntimeError):
            return WorkbenchIssue(
                "sql.dbt_failed",
                "SQL model failed",
                "dbt could not prepare or run the model.",
                "Check the model SQL and its input tables. Open Diagnostics for the dbt error.",
                field_path="sql",
            )
    return None
