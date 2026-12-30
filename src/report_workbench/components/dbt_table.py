"""Run a report-local dbt model against the selected month's database."""

import re
import shutil
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

import dagster as dg
import duckdb
from pydantic import Field

from report_workbench.dbt_cli import parse_project, run_model
from report_workbench.domain.artifacts import validate_single_row
from report_workbench.domain.identifiers import identifier, table_identifier
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.domain.sharing import Scope
from report_workbench.execution.relations import relation_sql
from report_workbench.outputs.inspection import export_table
from report_workbench.outputs.transactions import (
    protect_output,
    publication_transaction,
)
from report_workbench.reports.dbt import WORKBENCH_SCHEMA_MACRO
from report_workbench.reports.transactions import bundle_files
from report_workbench.runtime.filesystem import PROJECT_ROOT, project_path

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace


def _selected_model(manifest: dict, name: str) -> tuple[dict, str]:
    """Find one model and its validated schema-qualified relation."""
    models = [
        node
        for node in manifest["nodes"].values()
        if node["resource_type"] == "model" and node["name"] == name
    ]
    if len(models) != 1:
        raise IssueError(
            f"Expected one materialized dbt model named {name!r}",
            WorkbenchIssue(
                "sql.model_missing",
                "SQL model not resolved",
                "The project does not contain exactly one model with the configured name.",
                "Check the model name and project folder in SQL settings.",
            ),
        )
    node = models[0]
    table = f"{node['schema']}.{node['alias']}"
    table_identifier(table)
    return node, table


def dbt_variables(workspace: "ReportWorkspace") -> dict[str, str | None]:
    """Use the same database and period bounds for parse and materialization."""
    return {
        "duckdb_path": str(workspace.database_path),
        "partition_start": workspace.partition_start.date().isoformat(),
        "partition_end": workspace.partition_end.date().isoformat(),
        **(
            {"variant": workspace.variant}
            if workspace.variant is not None or workspace.shared
            else {}
        ),
    }


_INVOCATION_CONTEXT = re.compile(
    r"\b(?:run_started_at|invocation_id|thread_id|flags|modules|run_query|statement"
    r"|random|context|builtins)\b"
)
_NAMING_MACROS = (
    "generate_schema_name",
    "generate_alias_name",
    "generate_database_name",
)


def _uses_invocation_context(source: str) -> bool:
    return ("{{" in source or "{%" in source) and bool(
        _INVOCATION_CONTEXT.search(source)
    )


def _reusable_preflight(project: Path, manifest: dict) -> bool:
    """Keep fresh parses for authored code that can vary between dbt invocations."""
    # The manifest also covers package macros and models outside the project tree.
    for macro in manifest.get("macros", {}).values():
        if macro["package_name"] in {"dbt", "dbt_duckdb"}:
            continue
        source = macro["macro_sql"]
        if _uses_invocation_context(source):
            return False
        if macro["name"].endswith(_NAMING_MACROS) and (
            source.replace("\r\n", "\n").strip() != WORKBENCH_SCHEMA_MACRO.strip()
        ):
            return False
    for node in manifest.get("nodes", {}).values():
        if _uses_invocation_context(node.get("raw_code") or ""):
            return False
    try:
        return not any(
            _uses_invocation_context(path.read_text(encoding="utf-8"))
            for path in bundle_files(project)
            if path.suffix.casefold() in {".sql", ".yml", ".yaml", ".py"}
        )
    except (OSError, ValueError):
        return False


class DbtPreflight:
    """Keep successful dbt parses within one report run."""

    def __init__(self) -> None:
        self.manifests: dict[tuple[Path, tuple[tuple[str, str | None], ...]], dict] = {}
        self.fresh_projects: set[Path] = set()

    def manifest(
        self, project: Path, artifacts: Path, variables: dict[str, str | None]
    ) -> dict:
        if project in self.fresh_projects:
            return parse_project(project, artifacts, variables)
        key = (project, tuple(sorted(variables.items())))
        if key in self.manifests:
            return self.manifests[key]
        manifest = parse_project(project, artifacts, variables)
        if _reusable_preflight(project, manifest):
            self.manifests[key] = manifest
        else:
            self.fresh_projects.add(project)
        return manifest


@dg.resource
def dbt_preflight_resource() -> DbtPreflight:
    return DbtPreflight()


def _artifact_directory(workspace: "ReportWorkspace") -> Path:
    """Isolate each dbt invocation within the selected report workspace."""
    directory = workspace.directory / "dbt" / uuid4().hex
    if not directory.resolve().is_relative_to(workspace.directory.resolve()):
        raise ValueError("dbt artifact directory escapes the report workspace")
    directory.mkdir(parents=True)
    return directory


def planned_model_relations(
    workspace: "ReportWorkspace",
    base_path: Path,
    models: dict[str, tuple[str, str, str | None]],
    artifacts: Path | None = None,
) -> dict[str, str]:
    """Resolve report relations from the worker's preflight cache."""
    if artifacts is None:
        artifacts = _artifact_directory(workspace) / "preflight"
    parse = (
        workspace.dbt_preflight.manifest if workspace.dbt_preflight else parse_project
    )
    manifests: dict[Path, dict] = {}
    relations: dict[str, str] = {}
    variables = dbt_variables(workspace)
    for name, (model, project_dir, _target) in models.items():
        identifier(model)
        project = project_path(project_dir, base_path)
        if project not in manifests:
            manifests[project] = parse(
                project, artifacts / str(len(manifests)), variables
            )
        _, relations[name] = _selected_model(manifests[project], model)
    return relations


def assert_target_does_not_replace_dbt(
    workspace: "ReportWorkspace",
    base_path: Path,
    models: dict[str, tuple[str, str, str | None]],
    target_table: str,
    *,
    destination_label: str,
) -> None:
    """Protect an existing dbt relation before another step replaces its table."""
    if not models or not workspace.database_path.is_file():
        return
    schema, table_name = target_table.split(".")
    with duckdb.connect(str(workspace.database_path), read_only=True) as inspection:
        row = inspection.execute(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
            "WHERE lower(table_schema) = lower(?) AND lower(table_name) = lower(?))",
            [schema, table_name],
        ).fetchone()
        assert row is not None  # SELECT EXISTS always returns one row.
    if not row[0]:
        return
    relations = planned_model_relations(
        workspace,
        base_path,
        models,
        _artifact_directory(workspace) / "destination_preflight",
    )
    for sql_name, relation in relations.items():
        if relation.casefold() == target_table.casefold():
            raise ValueError(
                f"{destination_label} destination {target_table!r} would "
                f"replace SQL step {sql_name!r} output"
            )


@contextmanager
def _model_database(database: Path, single_row: bool):
    """Keep invalid single-row results out of the live partition database."""
    if not single_row:
        yield database
        return
    # dbt commits in another process. Stage a closed database with the same
    # filename so dbt resolves the same catalog. Only validated runs can publish.
    with TemporaryDirectory(dir=database.parent, prefix=".row-") as folder:
        staged = Path(folder) / database.name
        if database.with_suffix(".duckdb.wal").exists():
            raise ValueError(
                "Recover the DuckDB write-ahead log before staging a single-row model"
            )
        shutil.copyfile(database, staged)
        yield staged
        if staged.with_suffix(".duckdb.wal").exists():
            raise ValueError(
                "Cannot publish a single-row model with a pending DuckDB write-ahead log"
            )
        protect_output(database, staged=staged)


class DbtTableStep(dg.Model, dg.Resolvable):
    """Materialize one dbt model in the report month's existing DuckDB database.

    Attributes:
        type: Selects dbt materialization within a report's steps.
        depends_on: Local names of steps that must finish before dbt runs.
        dbt_model: Name of the single dbt model to select and verify.
        project_dir: dbt project/profile folder, relative to the configuration folder
            or absolute; defaults to dbt.
        expected_output: Require exactly one row or allow a table of any size.
        target_table: Expected output in schema.table form. Legacy steps may omit
            it and continue using dbt's configured schema and alias.
    """

    scope: Scope = "variant"

    type: Literal["dbt_table"] = "dbt_table"
    depends_on: list[str] = Field(default_factory=list)
    dbt_model: str
    project_dir: str = "dbt"
    target_table: str | None = None
    expected_output: Literal["table", "single_row"] = "table"

    def run(
        self,
        workspace: "ReportWorkspace",
        asset_name: str,
        base_path: Path = PROJECT_ROOT,
        protected_tables: dict[str, str] | None = None,
        peer_models: dict[str, tuple[str, str, str | None]] | None = None,
    ) -> dict[str, str | int]:
        """Materialize one model with dbt, then publish its inspection workbook.

        Args:
            workspace: The selected report/month's database and output directories.
            asset_name: Step name supplied by the containing report.
            base_path: Report configuration folder for resolving the dbt project path.
            protected_tables: Other report steps' declared table destinations.
            peer_models: Other SQL steps' model, project folder, and declared target.

        Returns:
            Dagster metadata with database, preview, and dbt artifact paths,
            the materialized table name, and its row count.
        """
        workspace.create()
        identifier(asset_name)
        identifier(self.dbt_model)
        if self.target_table is not None:
            table_identifier(self.target_table)
        project = project_path(self.project_dir, base_path)
        if not workspace.database_path.is_file():
            raise FileNotFoundError(f"Run ingestion first: {workspace.database_path}")
        artifacts = _artifact_directory(workspace)
        # The profile uses this database, and SQL receives [start, end) period bounds.
        variables = dbt_variables(workspace)
        models = {
            asset_name: (self.dbt_model, self.project_dir, self.target_table),
            **(peer_models or {}),
        }
        relations = planned_model_relations(
            workspace, base_path, models, artifacts / "preflight"
        )
        planned_table = relations[asset_name]
        if (
            self.target_table is not None
            and planned_table.casefold() != self.target_table.casefold()
        ):
            raise IssueError(
                f"Configured SQL destination {self.target_table!r} does not match "
                f"dbt model {self.dbt_model!r} output {planned_table!r}. "
                "Set the model's dbt schema and alias to match the destination.",
                WorkbenchIssue(
                    "sql.destination",
                    "SQL destination mismatch",
                    "The configured destination differs from the model's output table.",
                    "Match the destination table to the dbt schema and alias.",
                    field_path="target_table",
                ),
            )
        for other_name, (other_model, _other_dir, other_target) in (
            peer_models or {}
        ).items():
            other_table = relations[other_name]
            if (
                other_target is not None
                and other_table.casefold() != other_target.casefold()
            ):
                raise ValueError(
                    f"Configured SQL destination {other_target!r} for step "
                    f"{other_name!r} does not match dbt model {other_model!r} "
                    f"output {other_table!r}. Set the model's dbt schema and alias "
                    "to match the destination."
                )
        owners: dict[str, str] = {}
        for name, relation in relations.items():
            model = models[name][0]
            previous = owners.get(relation.casefold())
            if previous is not None:
                raise ValueError(
                    f"dbt output {relation!r} is shared by steps "
                    f"{previous!r} and {name!r}"
                )
            owners[relation.casefold()] = name
            for other_name, other_table in (protected_tables or {}).items():
                table_identifier(other_table)
                if name != other_name and relation.casefold() == other_table.casefold():
                    raise ValueError(
                        f"dbt model {model!r} would replace destination "
                        f"{relation!r} declared by step {other_name!r}"
                    )
        single_row = self.expected_output == "single_row"
        with (
            publication_transaction(),
            _model_database(workspace.database_path, single_row) as database,
        ):
            variables["duckdb_path"] = str(database)
            manifest, run_results = run_model(
                project, artifacts, self.dbt_model, variables
            )
            node, table = _selected_model(manifest, self.dbt_model)
            # A successful CLI exit can still skip a model or leave it unmaterialized.
            results = run_results["results"]
            if not any(
                result["unique_id"] == node["unique_id"]
                and result["status"] == "success"
                for result in results
            ):
                raise IssueError(
                    f"dbt did not successfully materialize {self.dbt_model!r}",
                    WorkbenchIssue(
                        "sql.not_materialized",
                        "SQL model did not produce a table",
                        "The model was skipped or did not finish successfully.",
                        "Check the model and its upstream dependencies, then rerun the SQL step.",
                    ),
                )
            if table.casefold() != planned_table.casefold():
                raise ValueError(
                    f"dbt model {self.dbt_model!r} changed output from {planned_table!r} "
                    f"to {table!r} after preflight"
                )
            preview = workspace.processed_dir / f"{asset_name}.xlsx"
            with duckdb.connect(str(database), read_only=True) as connection:
                if single_row:
                    row = connection.execute(
                        f"SELECT count(*) FROM {relation_sql(connection, table)}"
                    ).fetchone()
                    assert row is not None
                    validate_single_row(table, row[0])
                count = export_table(connection, table, preview)
        return {
            "database_path": str(workspace.database_path),
            "table": table,
            "row_count": count,
            "preview_path": str(preview),
            "dbt_artifacts_path": str(artifacts),
        }
