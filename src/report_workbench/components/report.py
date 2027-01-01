"""Build a report's asset graph from named steps sharing one report identity."""

import json
import os
from dataclasses import replace
from functools import lru_cache, partial
from pathlib import Path
from typing import Annotated, Any, Self

import dagster as dg
import duckdb
from pydantic import (
    BaseModel,
    Field,
    StrictStr,
    ValidationError,
    create_model,
    field_validator,
)

from report_workbench.addons import (
    ALLOW_UNAVAILABLE,
    AddOn,
    AddOnRegistry,
    AddOnStep,
    NodeTypes,
    UnavailableAddOnStep,
    load_registry,
    unavailable_message,
)
from report_workbench.components.dbt_table import (
    DbtTableStep,
    assert_target_does_not_replace_dbt,
    planned_model_relations,
)
from report_workbench.components.email_table import EmailTableStep
from report_workbench.components.excel_report import (
    ExcelReportStep,
    validate_template_input,
)
from report_workbench.components.excel_table import ExcelTableStep
from report_workbench.components.json_table import JsonTableStep
from report_workbench.components.sql_check import (
    Checks,
    build_check,
    check_dependencies,
)
from report_workbench.domain.artifacts import Artifact
from report_workbench.domain.identifiers import identifier, table_identifier
from report_workbench.domain.periods import PeriodType
from report_workbench.domain.report_graph import ReportGraph, source_asset_id
from report_workbench.domain.variants import validate_variants
from report_workbench.execution.asset_factory import asset_key, component_definitions
from report_workbench.execution.context import (
    ReportWorkspace,
    ValidatedPaths,
)
from report_workbench.execution.sql_checks import table_signature
from report_workbench.ingestion.acquisition import publish_file, type_record
from report_workbench.ingestion.outlook.publication import (
    fetch_attachment,
    fetch_outlook_mail,
    fetched_attachment,
    saved_mail_body,
)
from report_workbench.ingestion.sources import ReportSource
from report_workbench.outputs.records import read_file_record
from report_workbench.outputs.transactions import checksum
from report_workbench.reports.configuration import SCHEMA_VERSION, compatibility
from report_workbench.reports.period_headers import (
    resolve_period_path,
    resolve_report_filename,
)
from report_workbench.reports.publication import (
    PublicationSettings,
    available,
    partial_filename,
)
from report_workbench.reports.yaml import validate_mapping_names
from report_workbench.runtime.filesystem import project_path

ReportStep = (
    JsonTableStep
    | EmailTableStep
    | ExcelTableStep
    | DbtTableStep
    | ExcelReportStep
    | AddOnStep
)

_STEP_TYPES = {
    "json_table": JsonTableStep,
    "excel_table": ExcelTableStep,
    "email_table": EmailTableStep,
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

    def invoke(staged: Path | None = None) -> dict[str, str | int]:
        metadata = step.run(
            replace(workspace, staging_path=staged), asset_name, base_path
        )
        if set(metadata) & {"report_path", "published_source_path", "artifact_path"}:
            raise ValueError(f"Add-on {step.type!r} cannot choose a publication path")
        if metadata.get("preview_path") and not registration.descriptor.output:
            raise ValueError(
                f"Add-on {step.type!r} published an undeclared workbook preview"
            )
        return metadata

    if registration.descriptor.file_types:
        return publish_file(workspace, asset_name, registration.descriptor, invoke)
    if registration.descriptor.output == "processed_workbook":
        from report_workbench.outputs.transactions import protect_output

        protect_output(workspace.processed_dir / f"{asset_name}.xlsx")
    metadata = invoke()
    if (
        registration.descriptor.output_types
        and metadata.get("artifact_type") != "duckdb"
    ):
        raise ValueError(f"Add-on {step.type!r} must report artifact_type duckdb")
    if not registration.descriptor.output_types and "artifact_type" in metadata:
        raise ValueError(f"Add-on {step.type!r} reported an undeclared output")
    expected = workspace.processed_dir / f"{asset_name}.xlsx"
    preview = metadata.get("preview_path")
    if registration.descriptor.output == "processed_workbook" and (
        not isinstance(preview, str)
        or Path(preview) != expected
        or not expected.is_file()
    ):
        raise ValueError(
            f"Add-on {step.type!r} must publish its workbook at {expected}"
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
    # Dagster's template evaluation would coerce the version "0.1" to a float.
    schema_version: Annotated[
        str,
        dg.Resolver(
            lambda _context, value: value,
            model_field_type=str,
            inject_before_resolve=False,
        ),
    ] = SCHEMA_VERSION
    period_type: PeriodType = "monthly"
    variants: list[StrictStr] = Field(default_factory=list)
    storage_path: Annotated[str, Field(min_length=1)] | None = None
    output_storage: ReportOutputStorage | None = None
    publication: PublicationSettings = Field(default_factory=PublicationSettings)
    sources: dict[str, ReportSource] = Field(default_factory=dict)
    checks: Annotated[
        Checks,
        dg.Resolver(
            lambda _context, value: value,
            model_field_type=Checks,
            inject_before_resolve=False,
        ),
    ] = Field(default_factory=dict)
    steps: Annotated[
        dict[str, ReportStep],
        dg.Resolver(
            _resolve_steps,
            model_field_type=dict[str, dict[str, Any]],
            inject_before_resolve=False,
        ),
    ] = Field(default_factory=dict)

    @field_validator("schema_version")
    @classmethod
    def supported_schema(cls, value: str) -> str:
        compatibility({"schema_version": value}).require_current()
        return value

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
    ) -> ValidatedPaths:
        """Protect all report originals before any selected asset publishes files.

        Args:
            workspace: Paths for the selected month, including published storage.
            base_path: Report configuration folder for original workbook paths.
        """
        reporting_period = workspace.period
        # Check every original even when a shared-only selection has no account.
        validation_variant = workspace.variant or (
            self.variants[0] if self.variants else None
        )
        originals = [
            project_path(
                resolve_period_path(
                    source.path, reporting_period, variant=validation_variant
                ),
                base_path,
            )
            for source in self.sources.values()
            if source.path is not None
        ]
        outputs = [
            workspace.source_path(
                name,
                source.filename_for(name, reporting_period, variant=validation_variant),
            )
            for name, source in self.sources.items()
            if source.path is not None or source.api
        ]
        for name, step in self.steps.items():
            if isinstance(step, (JsonTableStep, ExcelTableStep, EmailTableStep)):
                outputs.append(workspace.inputs_dir / f"{name}.xlsx")
                if isinstance(step, ExcelTableStep) and step.source_path is not None:
                    originals.append(
                        project_path(
                            resolve_period_path(
                                step.source_path,
                                reporting_period,
                                variant=validation_variant,
                            ),
                            base_path,
                        )
                    )
                    outputs.append(
                        workspace.source_path(
                            f"{name}_source",
                            f"{name}_source{originals[-1].suffix.lower()}",
                        )
                    )
            elif isinstance(step, DbtTableStep):
                outputs.append(workspace.processed_dir / f"{name}.xlsx")
            elif isinstance(step, ExcelReportStep):
                originals.append(project_path(step.template_path, base_path))
                filename = resolve_report_filename(
                    step.output_filename, reporting_period, variant=validation_variant
                )
                outputs.append(workspace.report_path(filename))
                outputs.append(workspace.report_path(partial_filename(filename)))
            elif registration := registry.get(step.type):
                outputs.extend(
                    workspace.processed_dir / f"{name}.{kind}"
                    for kind in registration.descriptor.file_types
                )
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
        from report_workbench.ingestion.sources import mail_input_names
        from report_workbench.outputs.layout import exact_path

        declared = {
            exact_path(workspace.sources_dir / name)
            for name in mail_input_names(
                {
                    key: value.model_dump(exclude_none=True)
                    for key, value in self.sources.items()
                    if (value.outlook or value.attachment)
                    and ((value.scope == "shared") == workspace.shared)
                },
                reporting_period,
                workspace.variant,
            )
        }
        if any(str(path).casefold() in destinations for path in declared):
            raise ValueError("A mail input overlaps a generated source file")
        reserved = set(destinations)
        reserved.update(str(path).casefold() for path in [*originals, *declared])
        for source in self.sources.values():
            if source.attachment and source.attachment.fallback_path:
                fallback = resolve_period_path(
                    source.attachment.fallback_path,
                    reporting_period,
                    variant=validation_variant,
                )
                if os.path.normpath(fallback).casefold() in destinations:
                    raise ValueError(
                        "Network fallback overlaps a generated workbook path"
                    )
                reserved.add(os.path.normpath(fallback).casefold())

        return ValidatedPaths(declared, frozenset(reserved))

    def _artifact(
        self,
        workspace: ReportWorkspace,
        parent: str,
        types: NodeTypes,
        *,
        report_base: Path | None,
    ) -> Artifact:
        """Resolve one input using the same publication identity as the upstream asset."""
        source = parent.startswith("source:")
        name = parent.removeprefix("source:")
        if source:
            definition = self.sources[name]
            if definition.attachment:
                path = fetched_attachment(
                    workspace,
                    name,
                    definition.filename_for(
                        name, workspace.period, variant=workspace.variant
                    ),
                    settings=definition.attachment,
                    mail_settings=self.sources[definition.attachment.mail].outlook,
                )
                return Artifact(path.suffix.lower()[1:], path)
            if definition.path:
                filename = definition.filename_for(
                    name, workspace.period, variant=workspace.variant
                )
                path = workspace.fetched_source_path(name, filename)
                if not path.is_file():
                    raise FileNotFoundError(f"Fetch source {name!r} first: {path}")
                return Artifact(path.suffix.lower()[1:], path)
        elif types.output_types == ("duckdb",):
            step = self.steps[name]
            if isinstance(step, ExcelReportStep):
                raise TypeError(f"Expected a table from {name!r}")
            table = step.target_table
            if isinstance(step, DbtTableStep):
                if table is None and report_base is not None:
                    # A dbt project can set its own schema and alias.
                    table = planned_model_relations(
                        workspace,
                        report_base,
                        {name: (step.dbt_model, step.project_dir, None)},
                    )[name]
                return Artifact(
                    "duckdb", workspace.database_path, table, step.expected_output
                )
            if isinstance(step, ExcelTableStep) and step.value_lookups is not None:
                return Artifact("duckdb", workspace.database_path, table, "single_row")
            return Artifact("duckdb", workspace.database_path, table)

        report = self.steps.get(name) if not source else None
        stage = (
            "sources"
            if source
            else "reports"
            if isinstance(report, ExcelReportStep)
            else "processed"
        )
        if workspace.sandbox_path:
            from report_workbench.outputs.artifacts import ArtifactStore

            return ArtifactStore(workspace.sandbox_path).published_file(
                workspace, parent, stage
            )
        elif source:
            record = read_file_record(type_record(workspace, name, True))
            path = workspace.source_path(name, record.filename)
            record.verify(path)
            return Artifact(record.artifact_type, path)
        elif isinstance(report, ExcelReportStep):
            path = workspace.report_path(
                resolve_report_filename(
                    report.output_filename, workspace.period, variant=workspace.variant
                )
            )
        else:
            actual = type_record(workspace, name, source).read_text(encoding="ascii")
            if actual not in types.output_types:
                raise ValueError(
                    f"{parent!r} produced {actual!r}, expected {types.output_types}"
                )
            path = workspace.processed_dir / f"{name}.{actual}"
        if not path.is_file() or path.resolve() != path:
            raise FileNotFoundError(f"Run {parent!r} first: {path}")
        return Artifact(path.suffix.lower()[1:], path)

    def _run_step(
        self,
        workspace: ReportWorkspace,
        *,
        run,
        name: str,
        parents: tuple[str, ...],
        base_path: Path,
        declarations: dict[str, NodeTypes | None],
    ) -> dict[str, str | int]:
        consumer = declarations[name]
        if consumer is None:
            raise ValueError(unavailable_message(self.steps[name].type))
        inputs = {}
        report_base = (
            base_path if isinstance(self.steps[name], ExcelReportStep) else None
        )
        plan = workspace.input_plan
        if plan is not None:
            for parent, item in plan.items():
                if not available(item) or "table" not in item:
                    continue
                database = workspace.for_asset(parent).database_path
                if not database.is_file():
                    item.update(status="missing", reason="Period database unavailable")
                    continue
                with duckdb.connect(str(database), read_only=True) as db:
                    try:
                        _, fingerprint = table_signature(db, item["table"])
                    except duckdb.CatalogException:
                        item.update(
                            status="missing",
                            reason="Table unavailable in period database",
                        )
                        continue
                    if fingerprint != item["fingerprint"]:
                        item.update(
                            status="stale",
                            reason="Table no longer matches its validated output",
                        )
        for parent in parents:
            # Selected dependencies are available only when Dagster schedules
            # this consumer after their success. Never use a previous fingerprint.
            current = (
                plan is not None and plan.get(parent, {}).get("status") == "selected"
            )
            if (
                plan is not None
                and parent in plan
                and not current
                and not available(plan[parent])
            ):
                if report_base is not None:
                    continue
                raise ValueError(
                    f"Rerun {parent!r} before {name!r}: {plan[parent]['reason']}"
                )
            producer = declarations[parent]
            if producer is None:
                raise ValueError(unavailable_message(parent))
            if isinstance(self.steps[name], EmailTableStep):
                source = parent.removeprefix("source:")
                body = saved_mail_body(
                    workspace.for_asset(parent), source, self.sources[source].outlook
                )
                artifact = Artifact("mail", body)
            else:
                artifact = self._artifact(
                    workspace.for_asset(parent),
                    parent,
                    producer,
                    report_base=base_path
                    if parent in workspace.shared_assets
                    else report_base,
                )
            expected = plan.get(parent, {}).get("file_checksum") if plan else None
            if expected and checksum(artifact.path) != expected:
                raise ValueError(f"Rerun {parent!r}: saved file changed")
            if current and plan is not None:
                plan[parent] = {"status": "success", "table": artifact.table}
            if (
                report_base is not None
                and plan is not None
                and (parent not in plan or artifact.table != plan[parent].get("table"))
            ):
                raise ValueError(f"Unverified report input {parent!r}")
            if artifact.type not in producer.output_types:
                raise ValueError(
                    f"{parent!r} produced {artifact.type!r}, expected {producer.output_types}"
                )
            consumer.check_input(parent, (artifact.type,), name, actual=True)
            inputs[parent] = artifact
        worker = replace(workspace, inputs=inputs)
        from report_workbench.execution.shared_tables import shared_views

        with shared_views(worker):
            metadata = run(worker)
        if consumer.output_types == ("duckdb",):
            step = self.steps[name]
            table = (
                step.target_table
                if isinstance(step, AddOnStep)
                else metadata.get("table")
            )
            if isinstance(table, str):
                with duckdb.connect(
                    str(workspace.database_path), read_only=True
                ) as connection:
                    columns, fingerprint = table_signature(connection, table)
                    metadata["table"] = table
                    metadata["table_columns"] = json.dumps(columns)
                    metadata["output_version"] = fingerprint
        if consumer.output_types and not isinstance(self.steps[name], AddOnStep):
            metadata["artifact_type"] = consumer.output_types[0]
        return metadata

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
            source.api or source.outlook or source.attachment or source.addon
            for source in self.sources.values()
        ):
            raise ValueError("Steps should have at least 1 item")
        for name, source in self.sources.items():
            identifier(name)
            if source.addon:
                source.addon.bind(registry)
            if source.attachment:
                parent = self.sources.get(source.attachment.mail)
                if parent and (upstream_types := parent.types(registry)):
                    attachment_types = source.types(registry)
                    assert attachment_types is not None
                    attachment_types.check_input(
                        source.attachment.mail, upstream_types.output_types, name
                    )
                if parent is None or parent.outlook is None:
                    raise ValueError(
                        f"Connect Outlook Attachment {name!r} to an Outlook Mail source"
                    )
        destinations: dict[str, str] = {}
        declared_tables: dict[str, str] = {}
        for name, step in self.steps.items():
            identifier(name)
            target_table = (
                step.target_table
                if isinstance(
                    step,
                    (
                        JsonTableStep,
                        ExcelTableStep,
                        EmailTableStep,
                        DbtTableStep,
                        AddOnStep,
                    ),
                )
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
                direct_filename = (
                    f"{name}_source{Path(step.source_path).suffix.lower()}"
                )
                for source_name, source in self.sources.items():
                    if source.path is None:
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

        graph = ReportGraph.build(
            steps={name: step.depends_on for name, step in self.steps.items()},
            sources={
                name: source.attachment.mail if source.attachment else None
                for name, source in self.sources.items()
            },
            workbook_sources={
                name: step.source
                for name, step in self.steps.items()
                if isinstance(step, ExcelTableStep) and step.source is not None
            },
        )

        declarations = {
            **{
                source_asset_id(key): source.types(registry)
                for key, source in self.sources.items()
            },
            **{key: registry.types_for(step.type) for key, step in self.steps.items()},
        }
        from report_workbench.domain.sharing import shared_ids, validate_sharing

        definition = {
            "variants": self.variants,
            "sources": {
                k: v.model_dump(exclude_none=True) for k, v in self.sources.items()
            },
            "steps": {
                k: v.model_dump(exclude_none=True) for k, v in self.steps.items()
            },
        }
        shared = frozenset(shared_ids(definition))
        if shared:
            validate_sharing(definition)
        partitions = [*self.variants, "_shared"] if shared else self.variants
        parents = graph.parents
        for name, step in self.steps.items():
            if isinstance(step, EmailTableStep):
                parent = step.depends_on[0]
                if (
                    not parent.startswith("source:")
                    or not self.sources[parent.removeprefix("source:")].outlook
                ):
                    raise ValueError(f"Connect {name!r} to one Outlook Mail source")
            consumer = declarations[name]
            if consumer is None:
                continue  # Keep unavailable nodes editable; launching requires their registry.
            for upstream in parents[name]:
                producer = declarations[upstream]
                if producer is not None:
                    consumer.check_input(upstream, producer.output_types, name)
                    if isinstance(step, ExcelReportStep):
                        if upstream in declared_tables:
                            validate_template_input(upstream, declared_tables[upstream])
                        elif not isinstance(self.steps.get(upstream), DbtTableStep):
                            raise ValueError(
                                f"Report input {upstream!r} must declare target_table"
                            )
            if (
                isinstance(step, ExcelTableStep)
                and len(parents[name]) + int(step.source_path is not None) != 1
            ):
                raise ValueError(
                    f"Excel import {name!r} requires exactly one workbook input"
                )
        storage = (
            project_path(self.storage_path) if self.storage_path is not None else None
        )
        validate_paths = partial(
            self._validate_paths, base_path=context.path, registry=registry
        )
        gates, comparisons = check_dependencies(self.checks, declared_tables, graph)
        for check, inputs in comparisons.items():
            if check.split(":")[0] in shared and not set(inputs) <= shared:
                raise ValueError(
                    f"Check {check} on a shared table uses per-variant data. Move this check to the per-variant table."
                )
        definitions = []
        if self.checks:
            definitions.append(
                dg.Definitions(
                    asset_checks=[
                        build_check(
                            self.report_id,
                            target,
                            name,
                            rule,
                            comparisons[f"{target}:{name}"],
                            declared_tables,
                            self.period_type,
                            partitions,
                            storage,
                            shared,
                        )
                        for target, rules in self.checks.items()
                        for name, rule in rules.items()
                    ]
                )
            )
        for name, source in self.sources.items():
            source_id = source_asset_id(name)
            if source.addon:
                run_source = partial(
                    source.addon.fetch, source_name=name, registry=registry
                )
            elif source.api:
                run_source = partial(source.api.fetch, source_name=name)
            elif source.outlook:
                run_source = partial(
                    fetch_outlook_mail,
                    source_name=name,
                    settings=source.outlook,
                    attachment_variants=self.variants
                    if source.scope == "shared"
                    else (),
                    attachments=[
                        item.attachment
                        for item in self.sources.values()
                        if item.attachment and item.attachment.mail == name
                    ],
                )
            elif source.attachment:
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
                    asset_key(self.report_id, source_id),
                    [
                        asset_key(self.report_id, parent)
                        for parent in parents[source_id]
                    ],
                    run_source,
                    storage_path=storage,
                    validate_paths=validate_paths,
                    period_type=self.period_type,
                    variants=partitions,
                    shared_assets=shared,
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
                asset_key(self.report_id, parent) for parent in parents[name]
            ]
            dependencies.extend(
                asset_key(self.report_id, key)
                for key in sorted(gates[name].difference(parents[name]))
            )
            run_kwargs: dict[str, Any] = {
                "asset_name": name,
                "base_path": context.path,
            }
            if isinstance(step, (JsonTableStep, ExcelTableStep, EmailTableStep)):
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
            if isinstance(step, ExcelReportStep):
                run_kwargs["defaults"] = self.publication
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
                    asset_key(self.report_id, name),
                    dependencies,
                    partial(
                        self._run_step,
                        run=run,
                        name=name,
                        parents=parents[name],
                        base_path=context.path,
                        declarations=declarations,
                    ),
                    storage_path=storage,
                    validate_paths=validate_paths,
                    period_type=self.period_type,
                    variants=partitions,
                    shared_assets=shared,
                    use_dbt_preflight=bool(dbt_models)
                    and (
                        isinstance(
                            step,
                            (
                                ExcelTableStep,
                                EmailTableStep,
                                JsonTableStep,
                                DbtTableStep,
                                ExcelReportStep,
                            ),
                        )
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


def validate_report_settings(config: dict) -> None:
    """Validate input models without resolving Dagster templates or loading plug-ins."""
    ReportComponent.model().model_validate(config)
    for name, values in config.get("steps", {}).items():
        kind = values["type"]
        identifier(kind)
        if kind in _STEP_TYPES:
            try:
                _step_input_model(_STEP_TYPES[kind]).model_validate(values)
            except ValidationError as error:
                issue = error.errors(include_input=False)[0]
                field = ".".join(map(str, issue["loc"]))
                raise ValueError(
                    f"Invalid settings at steps.{name}.{field}. {issue['msg']}"
                ) from error
