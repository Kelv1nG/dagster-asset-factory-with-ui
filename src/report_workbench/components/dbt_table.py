"""Run a report-local dbt model against the selected month's database."""

from pathlib import Path
from typing import Literal
from uuid import uuid4

import dagster as dg
import duckdb
from pydantic import Field

from report_workbench.dbt_cli import run_model
from report_workbench.inspection_exports import export_table
from report_workbench.report_workspace import (
    PROJECT_ROOT,
    ReportWorkspace,
    identifier,
    project_path,
    table_identifier,
)


class DbtTableStep(dg.Model, dg.Resolvable):
    """Materialize one dbt model in the report month's existing DuckDB database.

    Attributes:
        type: Selects dbt materialization within a report's steps.
        depends_on: Local names of steps that must finish before dbt runs.
        dbt_model: Name of the single dbt model to select and verify.
        project_dir: dbt project/profile folder, relative to the configuration folder
            or absolute; defaults to dbt.
    """

    type: Literal["dbt_table"] = "dbt_table"
    depends_on: list[str] = Field(default_factory=list)
    dbt_model: str
    project_dir: str = "dbt"

    def run(
        self,
        workspace: ReportWorkspace,
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
    ) -> dict[str, str | int]:
        """Materialize one model with dbt, then publish its inspection workbook.

        Args:
            workspace: The selected report/month's database and output directories.
            asset_name: Step name supplied by the containing report.
            base_path: Report configuration folder for resolving the dbt project path.

        Returns:
            Dagster metadata with database, preview, and dbt artifact paths,
            the materialized table name, and its row count.
        """
        workspace.create()
        identifier(asset_name)
        identifier(self.dbt_model)
        project = project_path(self.project_dir, base_path)
        if not workspace.database_path.is_file():
            raise FileNotFoundError(f"Run ingestion first: {workspace.database_path}")
        # Isolate each invocation so verification cannot read a previous run's artifacts.
        artifacts = workspace.directory / "dbt" / uuid4().hex
        if not artifacts.resolve().is_relative_to(workspace.directory.resolve()):
            raise ValueError("dbt artifact directory escapes the report workspace")
        artifacts.mkdir(parents=True)
        # The profile uses this database; model SQL receives [start, end) month bounds.
        variables = {
            "duckdb_path": str(workspace.database_path),
            "partition_start": workspace.partition_start.date().isoformat(),
            "partition_end": workspace.partition_end.date().isoformat(),
        }
        manifest, run_results = run_model(project, artifacts, self.dbt_model, variables)
        models = [
            node
            for node in manifest["nodes"].values()
            if node["resource_type"] == "model" and node["name"] == self.dbt_model
        ]
        if len(models) != 1:
            raise ValueError(
                f"Expected one materialized dbt model named {self.dbt_model!r}"
            )
        node = models[0]
        # A successful CLI exit can still skip a model or leave it unmaterialized.
        results = run_results["results"]
        if not any(
            result["unique_id"] == node["unique_id"] and result["status"] == "success"
            for result in results
        ):
            raise ValueError(f"dbt did not successfully materialize {self.dbt_model!r}")
        # dbt configuration determines the actual relation's schema and alias.
        table = f"{node['schema']}.{node['alias']}"
        table_identifier(table)
        preview = workspace.processed_dir / f"{asset_name}.xlsx"
        with duckdb.connect(str(workspace.database_path), read_only=True) as connection:
            count = export_table(connection, table, preview)
        return {
            "database_path": str(workspace.database_path),
            "table": table,
            "row_count": count,
            "preview_path": str(preview),
            "dbt_artifacts_path": str(artifacts),
        }
