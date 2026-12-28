"""A root processing step for one complete JSON result."""

from pathlib import Path
from typing import Annotated, Literal, Self

import dagster as dg
from pydantic import Field, model_validator

from report_workbench.components.dbt_table import assert_target_does_not_replace_dbt
from report_workbench.domain.identifiers import identifier, table_identifier
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.http.authentication import (
    authenticator_digest,
    load_authenticator,
)
from report_workbench.ingestion.http.client import fetch_json, validate_url
from report_workbench.ingestion.http.records import api_frame, validate_fields
from report_workbench.ingestion.tables import publish_input
from report_workbench.reports.period_headers import resolve_period_header
from report_workbench.runtime.filesystem import PROJECT_ROOT


class ApiTableStep(dg.Model, dg.Resolvable):
    type: Literal["api_table"] = "api_table"
    depends_on: Annotated[list[str], Field(max_length=0)] = Field(default_factory=list)
    url: Annotated[str, dg.Resolver.passthrough()]
    target_table: str
    records_path: Annotated[str, dg.Resolver.passthrough()] = ""
    params: Annotated[dict[str, str], dg.Resolver.passthrough()] = Field(
        default_factory=dict
    )
    fields: Annotated[dict[str, str] | None, dg.Resolver.passthrough()] = None

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        validate_url(self.url)
        table_identifier(self.target_table)
        if self.records_path and not all(
            part.strip() for part in self.records_path.split(".")
        ):
            raise ValueError("Use dot-separated keys for Rows location.")
        if self.fields is not None:
            validate_fields(self.fields)
        if any(not key.strip() for key in self.params):
            raise ValueError("Use nonblank query parameter names.")
        return self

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
            destination_label="API",
        )
        params = {
            key: resolve_period_header(
                value, workspace.period, variant=workspace.variant
            )
            for key, value in self.params.items()
        }
        digest = (
            workspace.api_authenticator_digest
            if workspace.launch_id
            else authenticator_digest()
        )
        payload = fetch_json(self.url, params, auth=load_authenticator(digest))
        result = api_frame(payload, self.records_path, self.fields)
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
                    "API results could not be saved",
                    "Could not publish the API table or workbook. Check the destination and rerun.",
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
