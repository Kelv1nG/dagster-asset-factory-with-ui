"""Build a table from one verified JSON artifact."""

from pathlib import Path
from typing import Annotated, Literal, Self

import dagster as dg
from pydantic import Field, model_validator

from report_workbench.components.dbt_table import assert_target_does_not_replace_dbt
from report_workbench.domain.identifiers import identifier, table_identifier
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.domain.sharing import Scope
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.json_document import MAX_BYTES, parse_json
from report_workbench.ingestion.json_records import (
    MAX_ROWS,
    JsonFrame,
    Projection,
    json_frame,
    validate_fields,
)
from report_workbench.ingestion.tables import publish_input
from report_workbench.runtime.filesystem import PROJECT_ROOT


class JsonTableStep(dg.Model, dg.Resolvable):
    scope: Scope = "variant"
    type: Literal["json_table"] = "json_table"
    depends_on: Annotated[list[str], Field(min_length=1, max_length=1)]
    target_table: str
    records_path: Annotated[str, dg.Resolver.passthrough()] = ""
    fields: Annotated[dict[str, str | Projection] | None, dg.Resolver.passthrough()] = (
        None
    )
    expand: Annotated[list[str], dg.Resolver.passthrough()] = Field(
        default_factory=list
    )
    keep_empty: bool = True
    row_limit: int = Field(default=MAX_ROWS, ge=1, le=MAX_ROWS)

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        if not self.depends_on[0].startswith("source:"):
            raise ValueError("Connect one JSON source.")
        table_identifier(self.target_table)
        if self.records_path and not all(
            part.strip() for part in self.records_path.split(".")
        ):
            raise ValueError("Use dot-separated keys for Rows location.")
        if self.fields is not None:
            validate_fields(self.fields)
        if self.expand and (
            not self.fields or any(not key.strip() for key in self.expand)
        ):
            raise ValueError("Choose one array path and the fields to include.")
        return self

    def extract(self, path: Path) -> JsonFrame:
        with path.open("rb") as file:
            data = file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("JSON source exceeds 10 MiB.")
        try:
            payload = parse_json(data)
        except (ValueError, RecursionError, ArithmeticError):
            raise ValueError("Invalid JSON snapshot. Refresh the source.") from None
        return json_frame(
            payload,
            self.records_path,
            self.fields,
            expand=self.expand,
            keep_empty=self.keep_empty,
            row_limit=self.row_limit,
        )

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
        dbt_models: dict[str, tuple[str, str, str | None]] | None = None,
    ) -> dict[str, str | int]:
        identifier(asset_name)
        assert_target_does_not_replace_dbt(
            workspace,
            base_path,
            dbt_models or {},
            self.target_table,
            destination_label="JSON",
        )
        artifact = workspace.inputs[self.depends_on[0]]
        if artifact.type != "json":
            raise ValueError("Connect a JSON source.")
        result = self.extract(artifact.path)
        try:
            published = publish_input(
                workspace,
                asset_name,
                self.target_table,
                result.frame,
                json_columns=result.json_columns,
            )
        except Exception:  # noqa: BLE001
            # DuckDB and Excel exceptions may contain response data.
            published = None
        if published is None:
            raise IssueError.public(
                WorkbenchIssue(
                    "api.publish",
                    "JSON results could not be saved",
                    "Could not publish the JSON table or workbook. Check the destination and rerun.",
                    "Close open workbooks and check write access to the report folder.",
                )
            )
        preview, count = published
        return {
            "database_path": str(workspace.database_path),
            "table": self.target_table,
            "row_count": count,
            "preview_path": str(preview),
            "oversized_json_cells": result.oversized_json_cells,
        }
