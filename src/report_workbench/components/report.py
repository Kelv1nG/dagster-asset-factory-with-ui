"""Build a report's asset graph from named steps sharing one report identity."""

from functools import partial
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Annotated, Any, Self

import dagster as dg
from pydantic import BaseModel, Field, create_model

from report_workbench.components.dbt_table import DbtTableStep
from report_workbench.components.excel_report import ExcelReportStep
from report_workbench.components.excel_table import ExcelTableStep
from report_workbench.period_headers import resolve_period_path, resolve_report_filename
from report_workbench.report_sources import ReportSource
from report_workbench.report_workspace import (
    ReportWorkspace,
    component_definitions,
    identifier,
    project_path,
    table_identifier,
)
from report_workbench.report_yaml import validate_mapping_names

ReportStep = Annotated[
    ExcelTableStep | DbtTableStep | ExcelReportStep,
    Field(discriminator="type"),
]

_STEP_TYPES = {
    "excel_table": ExcelTableStep,
    "dbt_table": DbtTableStep,
    "excel_report": ExcelReportStep,
}


def _step_input_model(
    step_type: type[ExcelTableStep | DbtTableStep | ExcelReportStep],
) -> type[BaseModel]:
    """Keep Dagster's injectable fields with a required, literal step type tag."""
    fields: dict[str, Any] = {"type": (step_type.model_fields["type"].annotation, ...)}
    return create_model(
        f"{step_type.__name__}Input",
        __base__=step_type.model(),
        **fields,
    )


# Derive an input schema per variant, rather than a union of whole dictionaries.
# Dagster's schemas allow expressions returning complete lists or dictionaries.
_STEP_INPUT_MODELS: Any = (
    _step_input_model(ExcelTableStep)
    | _step_input_model(DbtTableStep)
    | _step_input_model(ExcelReportStep)
)
_STEP_INPUT: Any = Annotated[_STEP_INPUT_MODELS, Field(discriminator="type")]


def _resolve_steps(
    context: dg.ResolutionContext, steps: dict[str, BaseModel]
) -> dict[str, ReportStep]:
    """Resolve each variant's fields with its own source path and template scope."""
    validate_mapping_names(context)
    return {
        name: _STEP_TYPES[step.model_dump()["type"]].resolve_from_model(
            context.at_path(name), step
        )
        for name, step in steps.items()
    }


class ReportOutputStorage(dg.Model, dg.Resolvable):
    root: str | None = None
    layout: str | None = None


class ReportComponent(dg.Component, dg.Model, dg.Resolvable):
    """Own the shared identity and dependency graph of one report.

    Attributes:
        report_id: Stable identifier used for asset keys, grouping, and workspaces.
            Moving or renaming the report folder does not change this identity.
        storage_path: Complete published report folder, relative to the project root
            or absolute; None uses the local resources/<report_id> default.
        sources: Named original workbooks to fetch before table extraction.
        steps: Asset names mapped to typed processing settings. Each step's optional
            depends_on lists local step names, without a report prefix.
    """

    report_id: str
    storage_path: Annotated[str, Field(min_length=1)] | None = None
    output_storage: ReportOutputStorage | None = None
    sources: dict[str, ReportSource] = Field(default_factory=dict)
    steps: Annotated[
        dict[str, ReportStep],
        dg.Resolver(
            _resolve_steps,
            model_field_type=dict[str, _STEP_INPUT],
            inject_before_resolve=False,
        ),
    ] = Field(min_length=1)

    @classmethod
    def load(
        cls, attributes: BaseModel | None, context: dg.ComponentLoadContext
    ) -> Self:
        """Check named sources while the original YAML coordinates are available.

        Args:
            attributes: Parsed report settings, before template resolution.
            context: Component-loading context with the source YAML location.
        """
        validate_mapping_names(
            context.resolution_context.at_path("attributes").at_path("sources"),
            "source",
        )
        return super().load(attributes, context)

    def _validate_paths(self, workspace: ReportWorkspace, base_path: Path) -> None:
        """Protect all report originals before any selected asset publishes files.

        Args:
            workspace: Paths for the selected month, including published storage.
            base_path: Report configuration folder for original workbook paths.
        """
        reporting_period = workspace.partition_start.date()
        originals = [
            project_path(resolve_period_path(source.path, reporting_period), base_path)
            for source in self.sources.values()
        ]
        outputs = [
            workspace.source_path(name, source.filename_for(name, reporting_period))
            for name, source in self.sources.items()
        ]
        for name, step in self.steps.items():
            if isinstance(step, ExcelTableStep):
                outputs.append(workspace.inputs_dir / f"{name}.xlsx")
                if step.source_path is not None:
                    originals.append(
                        project_path(
                            resolve_period_path(step.source_path, reporting_period),
                            base_path,
                        )
                    )
                    outputs.append(workspace.source_path(f"{name}_source"))
            elif isinstance(step, DbtTableStep):
                outputs.append(workspace.processed_dir / f"{name}.xlsx")
            else:
                originals.append(project_path(step.template_path, base_path))
                outputs.append(
                    workspace.report_path(
                        resolve_report_filename(step.output_filename, reporting_period)
                    )
                )
        destinations = [str(path.resolve()).casefold() for path in outputs]
        if len(set(destinations)) != len(destinations):
            raise ValueError("Generated workbook paths must be distinct")
        for original in originals:
            if str(original.resolve()).casefold() in destinations:
                raise ValueError(
                    f"Original workbook conflicts with a generated path: {original}"
                )

    def build_defs(self, context: dg.ComponentLoadContext) -> dg.Definitions:
        """Validate the report graph and bind shared context to each step.

        Args:
            context: Dagster's loading context for the report configuration folder.

        Returns:
            Definitions with one monthly partitioned asset per named step.

        Raises:
            ValueError: An identifier, dependency reference, or graph is invalid.
        """
        identifier(self.report_id)
        source_names = {name.casefold() for name in self.sources}
        if len(source_names) != len(self.sources):
            raise ValueError("Source names must be unique ignoring case")
        if len({name.casefold() for name in self.steps}) != len(self.steps):
            raise ValueError("Step names must be unique ignoring case")
        for name in self.sources:
            identifier(name)
        destinations: dict[str, str] = {}
        declared_tables: dict[str, str] = {}
        for name, step in self.steps.items():
            identifier(name)
            target_table = (
                step.target_table
                if isinstance(step, ExcelTableStep | DbtTableStep)
                else None
            )
            if target_table is not None:
                table_identifier(target_table)
                previous = destinations.get(target_table.casefold())
                if previous is not None:
                    raise ValueError(
                        f"Destination table {target_table!r} for step {name!r} "
                        f"conflicts with step {previous!r}"
                    )
                destinations[target_table.casefold()] = name
                declared_tables[name] = target_table
            if isinstance(step, ExcelTableStep) and step.source_path is not None:
                direct_filename = f"{name}_source.xlsx"
                for source_name, source in self.sources.items():
                    if source.filename_mode == "original" and "{{" in source.path:
                        # A date-named copy is checked for this month at execution.
                        continue
                    if (
                        source.filename_for(source_name).casefold()
                        == direct_filename.casefold()
                    ):
                        raise ValueError(
                            f"Direct source snapshot name conflicts with named source {source_name!r}"
                        )
            if (
                isinstance(step, ExcelTableStep)
                and step.source is not None
                and step.source not in self.sources
            ):
                raise ValueError(f"Unknown source {step.source!r} for step {name!r}")
            for upstream in step.depends_on:
                identifier(upstream)
                if upstream not in self.steps:
                    raise ValueError(
                        f"Unknown dependency {upstream!r} for step {name!r}"
                    )
                if upstream == name:
                    raise ValueError(f"Step {name!r} cannot depend on itself")

        # Check the whole graph before creating assets; YAML order is immaterial.
        graph = {name: step.depends_on for name, step in self.steps.items()}
        try:
            tuple(TopologicalSorter(graph).static_order())
        except CycleError as error:
            raise ValueError(
                f"Report dependencies contain a cycle: {error.args[1]}"
            ) from error

        storage = (
            project_path(self.storage_path) if self.storage_path is not None else None
        )
        validate_paths = partial(self._validate_paths, base_path=context.path)
        definitions = [
            component_definitions(
                self.report_id,
                dg.AssetKey([self.report_id, "sources", name]),
                [],
                partial(source.fetch, source_name=name, base_path=context.path),
                storage_path=storage,
                validate_paths=validate_paths,
            )
            for name, source in self.sources.items()
        ]
        has_dbt = any(isinstance(step, DbtTableStep) for step in self.steps.values())
        # Bind values now so each asset keeps its own runner, name, and base folder.
        for name, step in self.steps.items():
            dependencies = [
                dg.AssetKey([self.report_id, upstream]) for upstream in step.depends_on
            ]
            run_kwargs: dict[str, Any] = {
                "asset_name": name,
                "base_path": context.path,
            }
            if isinstance(step, ExcelTableStep) and step.source is not None:
                dependencies.append(
                    dg.AssetKey([self.report_id, "sources", step.source])
                )
                run_kwargs["source_definition"] = self.sources[step.source]
            if isinstance(step, ExcelTableStep):
                run_kwargs["dbt_models"] = {
                    other_name: (
                        other_step.dbt_model,
                        other_step.project_dir,
                        other_step.target_table,
                    )
                    for other_name, other_step in self.steps.items()
                    if isinstance(other_step, DbtTableStep)
                }
            if isinstance(step, DbtTableStep):
                run_kwargs["protected_tables"] = {
                    other_name: table
                    for other_name, table in declared_tables.items()
                    if other_name != name
                }
                run_kwargs["peer_models"] = {
                    other_name: (
                        other_step.dbt_model,
                        other_step.project_dir,
                        other_step.target_table,
                    )
                    for other_name, other_step in self.steps.items()
                    if other_name != name and isinstance(other_step, DbtTableStep)
                }
            definitions.append(
                component_definitions(
                    self.report_id,
                    dg.AssetKey([self.report_id, name]),
                    dependencies,
                    partial(step.run, **run_kwargs),
                    storage_path=storage,
                    validate_paths=validate_paths,
                    use_dbt_preflight=has_dbt
                    and isinstance(step, (ExcelTableStep, DbtTableStep)),
                    deliver=isinstance(step, ExcelReportStep)
                    and bool(step.delivery_folder),
                )
            )
        return dg.Definitions.merge(*definitions)
