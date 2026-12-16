"""Build a report's asset graph from named steps sharing one report identity."""

import os
from functools import lru_cache, partial
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Annotated, Any, Self

import dagster as dg
from pydantic import BaseModel, Field, StrictStr, create_model, field_validator

from report_workbench.addons import (
    ALLOW_UNAVAILABLE,
    AddOn,
    AddOnRegistry,
    AddOnStep,
    UnavailableAddOnStep,
    load_registry,
    unavailable_message,
)
from report_workbench.components.dbt_table import (
    DbtTableStep,
    assert_target_does_not_replace_dbt,
)
from report_workbench.components.excel_report import ExcelReportStep
from report_workbench.components.excel_table import ExcelTableStep
from report_workbench.outlook_publication import fetch_attachment, fetch_outlook_mail
from report_workbench.period_headers import resolve_period_path, resolve_report_filename
from report_workbench.periods import PeriodType
from report_workbench.report_sources import ReportSource
from report_workbench.report_workspace import (
    ReportWorkspace,
    component_definitions,
    identifier,
    project_path,
    table_identifier,
)
from report_workbench.report_yaml import validate_mapping_names
from report_workbench.variants import validate_variants

ReportStep = ExcelTableStep | DbtTableStep | ExcelReportStep | AddOnStep

_STEP_TYPES = {
    "excel_table": ExcelTableStep,
    "dbt_table": DbtTableStep,
    "excel_report": ExcelReportStep,
}


@lru_cache(maxsize=64)
def _step_input_model(step_type: type[ReportStep]) -> type[BaseModel]:
    """Keep Dagster's injectable fields with a required, literal step type tag."""
    fields: dict[str, Any] = {"type": (step_type.model_fields["type"].annotation, ...)}
    return create_model(
        f"{step_type.__name__}Input",
        __base__=step_type.model(),
        **fields,
    )


def _resolve_steps(
    context: dg.ResolutionContext, steps: dict[str, dict[str, Any]]
) -> dict[str, ReportStep]:
    """Load each step through its own injectable Dagster settings model."""
    validate_mapping_names(context)
    registry = load_registry()
    resolved = {}
    for name, values in steps.items():
        kind = values.get("type")
        if not isinstance(kind, str):
            raise TypeError(f"Step {name!r} must declare a type")
        identifier(kind)
        step_type = _STEP_TYPES.get(kind) or registry.resolve(kind)
        if step_type is None:
            if not ALLOW_UNAVAILABLE.get() or kind == "source" or registry.get(kind):
                raise ValueError(unavailable_message(kind))
            resolved[name] = UnavailableAddOnStep.model_validate(values)
            continue
        model = _step_input_model(step_type).model_validate(values)
        resolved[name] = step_type.resolve_from_model(context.at_path(name), model)
    return resolved


def _run_addon(
    workspace: ReportWorkspace,
    *,
    step: AddOnStep,
    registration: AddOn,
    asset_name: str,
    base_path: Path,
    dbt_models: dict[str, tuple[str, str, str | None]],
) -> dict[str, str | int]:
    if step.target_table is not None:
        assert_target_does_not_replace_dbt(
            workspace,
            base_path,
            dbt_models,
            step.target_table,
            destination_label=f"Add-on {step.type!r}",
        )
    metadata = step.run(workspace, asset_name, base_path)
    expected = workspace.processed_dir / f"{asset_name}.xlsx"
    preview = metadata.get("preview_path")
    if registration.descriptor.output == "processed_workbook":
        if (
            not isinstance(preview, str)
            or Path(preview) != expected
            or not expected.is_file()
        ):
            raise ValueError(
                f"Add-on {step.type!r} must publish its workbook at {expected}"
            )
    elif preview:
        raise ValueError(
            f"Add-on {step.type!r} published an undeclared workbook preview"
        )
    if set(metadata) & {"report_path", "published_source_path"}:
        raise ValueError(
            f"Add-on {step.type!r} may only publish its declared processed workbook"
        )
    return metadata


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
        sources: Named files and mail to fetch independently or before processing.
        steps: Asset names mapped to typed processing settings. Each step's optional
            depends_on lists local step names, without a report prefix.
    """

    report_id: str
    period_type: PeriodType = "monthly"
    variants: list[StrictStr] = Field(default_factory=list)
    storage_path: Annotated[str, Field(min_length=1)] | None = None
    output_storage: ReportOutputStorage | None = None
    sources: dict[str, ReportSource] = Field(default_factory=dict)
    steps: Annotated[
        dict[str, ReportStep],
        dg.Resolver(
            _resolve_steps,
            model_field_type=dict[str, dict[str, Any]],
            inject_before_resolve=False,
        ),
    ] = Field(default_factory=dict)

    @field_validator("variants")
    @classmethod
    def configured_variants(cls, values: list[str]) -> list[str]:
        return list(validate_variants(values))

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

    def _validate_paths(
        self, workspace: ReportWorkspace, base_path: Path, registry: AddOnRegistry
    ) -> None:
        """Protect all report originals before any selected asset publishes files.

        Args:
            workspace: Paths for the selected month, including published storage.
            base_path: Report configuration folder for original workbook paths.
        """
        reporting_period = workspace.period
        originals = [
            project_path(
                resolve_period_path(
                    source.path, reporting_period, variant=workspace.variant
                ),
                base_path,
            )
            for source in self.sources.values()
            if source.path is not None
        ]
        outputs = [
            workspace.source_path(
                name,
                source.filename_for(name, reporting_period, variant=workspace.variant),
            )
            for name, source in self.sources.items()
            if source.path is not None or source.addon
        ]
        for name, step in self.steps.items():
            if isinstance(step, ExcelTableStep):
                outputs.append(workspace.inputs_dir / f"{name}.xlsx")
                if step.source_path is not None:
                    originals.append(
                        project_path(
                            resolve_period_path(
                                step.source_path,
                                reporting_period,
                                variant=workspace.variant,
                            ),
                            base_path,
                        )
                    )
                    outputs.append(workspace.source_path(f"{name}_source"))
            elif isinstance(step, DbtTableStep):
                outputs.append(workspace.processed_dir / f"{name}.xlsx")
            elif isinstance(step, ExcelReportStep):
                originals.append(project_path(step.template_path, base_path))
                outputs.append(
                    workspace.report_path(
                        resolve_report_filename(
                            step.output_filename,
                            reporting_period,
                            variant=workspace.variant,
                        )
                    )
                )
            elif registration := registry.get(step.type):
                if registration.descriptor.output == "processed_workbook":
                    outputs.append(workspace.processed_dir / f"{name}.xlsx")
        destinations = [str(path.resolve()).casefold() for path in outputs]
        if len(set(destinations)) != len(destinations):
            raise ValueError("Generated workbook paths must be distinct")
        for original in originals:
            if str(original.resolve()).casefold() in destinations:
                raise ValueError(
                    f"Original workbook conflicts with a generated path: {original}"
                )
        for source in self.sources.values():
            if source.attachment and source.attachment.fallback_path:
                fallback = resolve_period_path(
                    source.attachment.fallback_path,
                    reporting_period,
                    variant=workspace.variant,
                )
                if os.path.normpath(fallback).casefold() in destinations:
                    raise ValueError(
                        "Network fallback overlaps a generated workbook path"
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
        registry = load_registry()
        source_names = {name.casefold() for name in self.sources}
        if len(source_names) != len(self.sources):
            raise ValueError("Source names must be unique ignoring case")
        if len({name.casefold() for name in self.steps}) != len(self.steps):
            raise ValueError("Step names must be unique ignoring case")
        if not self.steps and not any(
            source.outlook or source.attachment or source.addon
            for source in self.sources.values()
        ):
            raise ValueError("Steps should have at least 1 item")
        for name, source in self.sources.items():
            identifier(name)
            if source.addon:
                source.addon.bind(registry)
            if source.attachment:
                parent = self.sources.get(source.attachment.mail)
                if parent is None or parent.outlook is None:
                    raise ValueError(
                        f"Connect Outlook Attachment {name!r} to an Outlook Mail source"
                    )
        destinations: dict[str, str] = {}
        declared_tables: dict[str, str] = {}
        for name, step in self.steps.items():
            identifier(name)
            if (
                self.variants
                and isinstance(step, ExcelReportStep)
                and any(
                    "run" in bindings
                    for bindings in (
                        step.table_bindings,
                        step.row_bindings,
                        step.scalar_bindings,
                    )
                )
            ):
                raise ValueError(
                    f"Rename the run binding in step {name!r}; variant reports reserve it for run.variant"
                )
            target_table = (
                step.target_table
                if isinstance(step, (ExcelTableStep, DbtTableStep, AddOnStep))
                and not isinstance(step, UnavailableAddOnStep)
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
                    if source.path is None and not source.addon:
                        continue
                    if (
                        source.filename_mode == "original"
                        and source.path
                        and "{{" in source.path
                    ):
                        # A date-named copy is checked for this month at execution.
                        continue
                    if (
                        direct_filename.casefold()
                        == source.filename_for(source_name).casefold()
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
            if isinstance(step, ExcelTableStep) and step.source is not None:
                source = self.sources[step.source]
                if source.output_format not in step.accepted_input_formats:
                    raise ValueError(
                        f"Step {name!r} requires a workbook source or an Outlook Attachment with an .xlsx file"
                    )
            for upstream in step.depends_on:
                if upstream.startswith("source:"):
                    source = self.sources.get(upstream.removeprefix("source:"))
                    if source is None or source.attachment is None:
                        raise ValueError(
                            f"Unknown Outlook Attachment dependency {upstream!r} for step {name!r}"
                        )
                    continue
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
        validate_paths = partial(
            self._validate_paths, base_path=context.path, registry=registry
        )
        definitions = []
        for name, source in self.sources.items():
            dependencies = []
            if source.addon:
                run_source = partial(
                    source.addon.fetch, source_name=name, registry=registry
                )
            elif source.outlook:
                run_source = partial(
                    fetch_outlook_mail, source_name=name, settings=source.outlook
                )
            elif source.attachment:
                dependencies = [
                    dg.AssetKey([self.report_id, "sources", source.attachment.mail])
                ]
                run_source = partial(
                    fetch_attachment,
                    source_name=name,
                    settings=source.attachment,
                    mail_settings=self.sources[source.attachment.mail].outlook,
                )
            else:
                run_source = partial(
                    source.fetch, source_name=name, base_path=context.path
                )
            definitions.append(
                component_definitions(
                    self.report_id,
                    dg.AssetKey([self.report_id, "sources", name]),
                    dependencies,
                    run_source,
                    storage_path=storage,
                    validate_paths=validate_paths,
                    period_type=self.period_type,
                    variants=self.variants,
                )
            )
        dbt_models = {
            name: (step.dbt_model, step.project_dir, step.target_table)
            for name, step in self.steps.items()
            if isinstance(step, DbtTableStep)
        }
        # Bind values now so each asset keeps its own runner, name, and base folder.
        for name, step in self.steps.items():
            dependencies = [
                dg.AssetKey(
                    [self.report_id, "sources", upstream.removeprefix("source:")]
                )
                if upstream.startswith("source:")
                else dg.AssetKey([self.report_id, upstream])
                for upstream in step.depends_on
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
                run_kwargs["dbt_models"] = dbt_models
            if isinstance(step, DbtTableStep):
                run_kwargs["protected_tables"] = {
                    other_name: table
                    for other_name, table in declared_tables.items()
                    if other_name != name
                }
                run_kwargs["peer_models"] = {
                    other_name: model
                    for other_name, model in dbt_models.items()
                    if other_name != name
                }
            run = partial(step.run, **run_kwargs)
            if isinstance(step, AddOnStep) and (
                registration := registry.get(step.type)
            ):
                run = partial(
                    _run_addon,
                    step=step,
                    registration=registration,
                    dbt_models=dbt_models,
                    **run_kwargs,
                )
            definitions.append(
                component_definitions(
                    self.report_id,
                    dg.AssetKey([self.report_id, name]),
                    dependencies,
                    run,
                    storage_path=storage,
                    validate_paths=validate_paths,
                    period_type=self.period_type,
                    variants=self.variants,
                    use_dbt_preflight=bool(dbt_models)
                    and (
                        isinstance(step, (ExcelTableStep, DbtTableStep))
                        or (
                            isinstance(step, AddOnStep)
                            and step.target_table is not None
                        )
                    ),
                    deliver=isinstance(step, ExcelReportStep)
                    and bool(step.delivery_folder),
                )
            )
        return dg.Definitions.merge(*definitions)
