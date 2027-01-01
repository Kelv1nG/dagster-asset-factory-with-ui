"""Recover missing receipts without taking ownership from a later publication."""

import re
from datetime import datetime
from pathlib import Path

from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.sharing import SHARED
from report_workbench.outputs.layout import OutputPolicy
from report_workbench.outputs.records import FileRecord, read_file_record
from report_workbench.outputs.registration import ArtifactRegistry
from report_workbench.reports.period_headers import resolve_report_filename


def _missing_files(
    registry: ArtifactRegistry, entry: dict, known: set[tuple[str, str, str]]
) -> tuple[list[tuple[str, str, str]], dict[str, FileRecord]]:
    """Infer only the filenames supported by successful results from this journal."""
    config = entry.get("configuration", {})
    variant = entry.get("variant")
    missing = []
    source_records: dict[str, FileRecord] = {}
    for asset, status in entry.get("nodes", {}).items():
        if status != "SUCCESS":
            continue
        outputs = []
        if asset.startswith("source:"):
            source_name = asset.removeprefix("source:")
            source_config = config.get("sources", {}).get(source_name)
            if source_config is None:
                filename = source_name + ".xlsx"
            elif addon := source_config.get("addon"):
                if any(item[:2] == (asset, "sources") for item in known):
                    continue
                try:
                    record = read_file_record(
                        registry.type_record(entry["id"], "sources", source_name)
                    )
                except FileNotFoundError:
                    if not (actual := addon.get("output_format")):
                        continue
                    filename = source_name + "." + actual
                except (OSError, ValueError):
                    continue
                else:
                    source_records[asset] = record
                    filename = record.filename
            elif source_config.get("attachment") or source_config.get("outlook"):
                continue
            else:
                from report_workbench.ingestion.sources import (
                    configured_source_filenames,
                )

                try:
                    period = ReportPeriod.parse(entry["month"])
                    (filename,) = configured_source_filenames(
                        source_name, source_config, period, variant=variant
                    )
                except (KeyError, TypeError, ValueError):
                    continue
            outputs.append(("sources", filename))
        elif asset in config.get("steps", {}):
            step = config["steps"][asset]
            if step["type"] in {"excel_table", "email_table", "json_table"}:
                outputs.append(("inputs", asset + ".xlsx"))
                if step.get("source_path"):
                    outputs.append(
                        (
                            "sources",
                            asset
                            + "_source"
                            + Path(step["source_path"]).suffix.lower(),
                        )
                    )
            elif step["type"] == "dbt_table" or asset in entry.get(
                "addon_workbooks", ()
            ):
                outputs.append(("processed", asset + ".xlsx"))
            elif step["type"] == "excel_report":
                try:
                    period = ReportPeriod.parse(entry["month"])
                    filename = resolve_report_filename(
                        step["output_filename"], period, variant=variant
                    )
                except (KeyError, ValueError):
                    continue
                if entry.get("publications", {}).get(asset, {}).get("partial"):
                    from report_workbench.reports.publication import (
                        partial_filename,
                    )

                    filename = partial_filename(filename)
                outputs.append(("reports", filename))
            elif not any(item[:2] == (asset, "processed") for item in known):
                if actual := _recorded_type(registry, entry["id"], "processed", asset):
                    outputs.append(("processed", f"{asset}.{actual}"))
        for stage, filename in outputs:
            if (asset, stage, filename) in known:
                continue
            missing.append((asset, stage, filename))
    return missing, source_records


def _recorded_type(
    registry: ArtifactRegistry, launch_id: str, stage: str, name: str
) -> str | None:
    try:
        actual = registry.type_record(launch_id, stage, name).read_text(
            encoding="ascii"
        )
    except (OSError, ValueError):
        return None
    return actual if re.fullmatch("[a-z0-9]+", actual) else None


def reconcile_all(registry: ArtifactRegistry, entries: list[dict]) -> None:
    known: dict[str, set[tuple[str, str, str]]] = {}
    owned = set()
    for item in registry.entries():
        owned.add(Path(item["path"]))
        known.setdefault(item["run_id"], set()).add(
            (item["asset_id"], item["stage"], item["name"])
        )
    for entry in sorted(entries, key=lambda item: item["created_at"], reverse=True):
        reconcile(registry, entry, known=known.get(entry["id"], set()), owned=owned)


def reconcile(
    registry: ArtifactRegistry,
    entry: dict,
    *,
    known: set[tuple[str, str, str]] | None = None,
    owned: set[Path] | None = None,
) -> None:
    """Recover missing receipts from durable successful native asset results."""
    if not entry.get("output_policy"):
        return  # Older runs are discovered by the resources adapter.
    if known is None or owned is None:
        records = registry.entries()
        owned = {Path(item["path"]) for item in records}
        known = {
            (item["asset_id"], item["stage"], item["name"])
            for item in records
            if item["run_id"] == entry["id"]
        }
    missing, source_records = _missing_files(registry, entry, known)
    if not missing:
        return  # Do not contact old roots for fully recorded runs.
    try:
        policy = OutputPolicy.from_dict(entry["output_policy"])
    except (OSError, ValueError):
        return
    when = int(
        (
            entry.get("end_time")
            or datetime.fromisoformat(entry["created_at"]).timestamp()
        )
        * 1_000_000_000
    )
    for asset, stage, filename in missing:
        variant = (
            SHARED if asset in entry.get("shared_assets", ()) else entry.get("variant")
        )
        try:
            path = policy.file_path(
                entry["report_id"],
                entry["month"],
                stage,
                filename,
                entry["report_location"],
                variant=variant,
            )
            if asset in source_records:
                source_records[asset].verify(path)
                if path in owned:
                    previous = max(
                        (
                            item
                            for item in registry.entries()
                            if Path(item["path"]) == path
                        ),
                        key=lambda item: (item["published_at"], item["id"]),
                        default=None,
                    )
                    if (
                        not previous
                        or previous["asset_id"] != asset
                        or previous["published_at"] >= when
                    ):
                        continue
            elif path in owned:
                continue
            if path.is_file():
                registry.publish(
                    policy,
                    entry["report_id"],
                    entry["month"],
                    entry["report_location"],
                    asset,
                    entry["id"],
                    [(stage, path)],
                    published_at=when,
                    # Table fingerprints describe DuckDB rows, not inspection files.
                    source_fingerprint=entry.get("fingerprints", {}).get(asset)
                    if asset.startswith("source:")
                    else None,
                    partial=bool(
                        entry.get("publications", {}).get(asset, {}).get("partial")
                    ),
                    variant=variant,
                )
                owned.add(path)
        except (OSError, ValueError):
            continue
