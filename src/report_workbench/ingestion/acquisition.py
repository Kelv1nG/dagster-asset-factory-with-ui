"""Acquire and stage named inputs and provider files for publication."""

import shutil
import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from excel_data_reader import ExcelReader

from report_workbench.addons import (
    BUILTINS,
    AddOnRegistry,
    Registration,
    unavailable_message,
)
from report_workbench.domain.identifiers import identifier
from report_workbench.domain.issues import MissingFileIssue, WorkbenchIssue
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.report_graph import source_asset_id
from report_workbench.execution.context import ReportWorkspace
from report_workbench.ingestion.http.authentication import (
    authenticator_digest,
    load_authenticator,
)
from report_workbench.ingestion.http.client import fetch_snapshot
from report_workbench.outputs.inspection import atomic_output
from report_workbench.outputs.layout import (
    exact_path,
    validate_source_filename,
)
from report_workbench.outputs.records import FileRecord, write_file_record
from report_workbench.outputs.sources import source_output
from report_workbench.outputs.transactions import checksum, publication_transaction
from report_workbench.reports.period_headers import (
    resolve_period_header,
    resolve_period_path,
    resolve_raw_period_path,
)
from report_workbench.runtime.filesystem import project_path

if TYPE_CHECKING:
    from report_workbench.ingestion.sources import ApiSource, ReportSource, SourceAddOn


def copy_source(
    source: Path, destination: Path, workspace: ReportWorkspace, asset_id: str
) -> None:
    """Publish a complete workbook snapshot while preserving an existing copy on failure."""
    if not source.is_file():
        raise MissingFileIssue(
            f"Excel source does not exist: {source}",
            WorkbenchIssue(
                "file.missing",
                "Source workbook not found",
                "The source workbook is unavailable for the selected period.",
                "Check the workbook path, date in the filename and network connection.",
                field_path="path" if asset_id.startswith("source:") else "source_path",
            ),
        )
    if (
        source.suffix.lower()[1:] not in BUILTINS["source"].output_types
        or source.suffix.lower() != destination.suffix.lower()
    ):
        raise ValueError("Use a matching .xls or .xlsx source and snapshot extension")
    if source.resolve() == destination.resolve():
        raise ValueError(
            "The source original and snapshot destination must be different"
        )
    with source_output(workspace, asset_id, destination) as temporary:
        shutil.copyfile(source, temporary)


def normalize_source_result(
    value: object,
    name: str,
    descriptor: Registration,
    *,
    period: ReportPeriod,
    variant: str | None = None,
) -> tuple[str, str]:
    """Accept a type or a provider result, without accepting publication paths."""
    result = value if isinstance(value, dict) else {"artifact_type": value}
    if result.keys() - {"artifact_type", "filename"}:
        raise ValueError(f"{descriptor.id!r} returned unexpected source result fields")
    actual = result.get("artifact_type")
    if not isinstance(actual, str) or actual not in descriptor.file_types:
        raise ValueError(
            f"{descriptor.id!r} reported {actual!r}, expected one of {list(descriptor.file_types)}"
        )
    filename = result.get("filename", f"{name}.{actual}")
    if not isinstance(filename, str) or not filename:
        raise ValueError("Expected a source filename")
    filename = validate_source_filename(
        resolve_period_path(filename, period, variant=variant)
    )
    if Path(filename).suffix.lower() != f".{actual}":
        raise ValueError(f"Source filename {filename!r} must have extension .{actual}")
    return actual, filename


def validate_source_payload(temporary: Path, actual: str) -> None:
    if actual in {"xls", "xlsx"}:
        try:
            with ExcelReader.open(temporary):
                pass
        except Exception as error:
            raise ValueError(
                f"Provider did not produce a readable {actual} workbook"
            ) from error


@publication_transaction()
def publish_file(
    workspace: ReportWorkspace,
    name: str,
    descriptor: Registration,
    produce: Callable[[Path], dict[str, str | int]],
) -> dict[str, str | int]:
    """Check a provider's completed file and reported type before atomic publication."""
    identifier(name)
    source = descriptor.kind == "source"
    # Leave the staging directory before committing the replacement. On Windows
    # a provider that forgot to close its file can fail during cleanup.
    with (
        ExitStack() as publication,
        tempfile.TemporaryDirectory(dir=workspace.directory) as folder,
    ):
        staged = Path(folder) / "artifact"
        metadata = produce(staged)
        actual = metadata.get("artifact_type")
        if not isinstance(actual, str) or actual not in descriptor.file_types:
            raise ValueError(
                f"{descriptor.id!r} reported {actual!r}, expected one of {list(descriptor.file_types)}"
            )
        if (
            staged.resolve() != staged
            or not staged.is_file()
            or not staged.stat().st_size
        ):
            raise ValueError(
                f"{descriptor.id!r} did not produce a complete {actual} file"
            )
        filename = str(metadata["filename"]) if source else f"{name}.{actual}"
        if source:
            destination = workspace.source_path(name, filename)
        elif workspace.output_policy:
            destination = workspace.output_policy.file_path(
                workspace.report_name,
                workspace.period.key,
                "processed",
                filename,
                workspace.report_location,
                variant=workspace.storage_variant,
            )
        else:
            destination = workspace.processed_dir / filename
            if destination.resolve() != destination:
                raise ValueError("Artifact destination cannot be redirected")
        temporary = publication.enter_context(
            source_output(workspace, source_asset_id(name), destination, addon=True)
            if source
            else atomic_output(destination)
        )
        shutil.copyfile(staged, temporary)
        size = temporary.stat().st_size
        if source:
            validate_source_payload(temporary, actual)
            record = FileRecord(
                artifact_type=actual, filename=filename, sha256=checksum(temporary)
            )
    record_path = type_record(workspace, name, source)
    if source:
        write_file_record(record_path, record)
    else:
        with atomic_output(record_path) as output:
            output.write_text(actual, encoding="ascii")
    return {
        **metadata,
        "source_path" if source else "artifact_path": str(destination),
        "size_bytes": size,
    }


def type_record(workspace: ReportWorkspace, name: str, source: bool) -> Path:
    stage = "sources" if source else "processed"
    if workspace.sandbox_path and workspace.launch_id:
        from report_workbench.outputs.artifacts import ArtifactStore

        return ArtifactStore(workspace.sandbox_path).type_record(
            workspace.launch_id, stage, name
        )
    return exact_path(workspace.directory / "artifacts" / stage / identifier(name))


def fetch_addon(
    source: "SourceAddOn",
    workspace: ReportWorkspace,
    source_name: str,
    registry: AddOnRegistry,
) -> dict[str, str | int]:
    bound = source.bind(registry)
    if not bound:
        raise ValueError(unavailable_message(source.id))
    entry, settings = bound
    settings = {
        key: resolve_raw_period_path(value, workspace.period, variant=workspace.variant)
        if isinstance(value, str)
        else value
        for key, value in settings.items()
    }
    provider = entry.provider
    assert provider is not None

    def produce(staged: Path) -> dict[str, str | int]:
        result = provider(
            settings=settings,
            period=workspace.period,
            variant=workspace.variant,
            staging_path=staged,
        )
        actual, filename = normalize_source_result(
            result,
            source_name,
            entry.descriptor,
            period=workspace.period,
            variant=workspace.variant,
        )
        return {"artifact_type": actual, "filename": filename}

    return publish_file(workspace, source_name, entry.descriptor, produce)


@publication_transaction()
def fetch_api(
    source: "ApiSource", workspace: ReportWorkspace, source_name: str
) -> dict[str, str | int]:
    params = {
        key: resolve_period_header(value, workspace.period, variant=workspace.variant)
        for key, value in source.params.items()
    }
    digest = (
        workspace.api_authenticator_digest
        if workspace.launch_id
        else authenticator_digest()
    )
    filename = f"{identifier(source_name)}.json"
    path = workspace.source_path(source_name, filename)
    data = fetch_snapshot(source.url, params, auth=load_authenticator(digest))
    with source_output(workspace, source_asset_id(source_name), path) as temporary:
        temporary.write_bytes(data)
        record = FileRecord(
            artifact_type="json", filename=filename, sha256=checksum(temporary)
        )
    if not workspace.sandbox_path:
        write_file_record(type_record(workspace, source_name, True), record)
    return {
        "artifact_type": "json",
        "source_path": str(path),
        "size_bytes": len(data),
        "output_version": record.sha256,
    }


def fetch_workbook(
    source: "ReportSource",
    workspace: ReportWorkspace,
    source_name: str,
    base_path: Path,
) -> dict[str, str | int]:
    workspace.create()
    assert source.path is not None
    original = project_path(
        resolve_period_path(source.path, workspace.period, variant=workspace.variant),
        base_path,
    )
    snapshot = workspace.source_path(
        source_name,
        source.filename_for(source_name, workspace.period, variant=workspace.variant),
    )
    copy_source(original, snapshot, workspace, source_asset_id(source_name))
    return {
        "original_path": str(original),
        "artifact_type": snapshot.suffix[1:].lower(),
        "source_path": str(snapshot),
        "size_bytes": snapshot.stat().st_size,
    }
