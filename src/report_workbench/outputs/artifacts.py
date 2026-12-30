"""Durable publication receipts for workbook links and fetched-source reuse."""

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote
from uuid import uuid4

from report_workbench.domain.artifacts import Artifact
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.variants import variant_segment
from report_workbench.outputs.layout import (
    STAGES,
    OutputPolicy,
    exact_path,
    validate_identity,
    validate_source_filename,
)
from report_workbench.outputs.ownership import (
    MARKER,
    check_directory,
    claim_directory,
    output_identity,
)
from report_workbench.outputs.records import FileRecord, read_file_record
from report_workbench.outputs.transactions import checksum, publication_transaction
from report_workbench.reports.period_headers import resolve_report_filename
from report_workbench.runtime.filesystem import atomic_text

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace


class ArtifactStore:
    def __init__(self, sandbox: Path):
        self.sandbox = sandbox.resolve()
        self.folder = self.sandbox / "state/output-artifacts"

    def _committed(self, entry: dict) -> bool:
        group = entry.get("publication_group")
        return group is None or (
            isinstance(group, str)
            and bool(re.fullmatch("[a-f0-9]{32}", group))
            and exact_path(self.folder / "committed" / group).is_file()
        )

    def entries(self) -> list[dict]:
        exact_path(self.folder)
        result = []
        for path in self.folder.glob("*.json"):
            if not re.fullmatch(r"[a-f0-9]{32}", path.stem):
                continue
            try:
                exact_path(path)
                entry = json.loads(path.read_text(encoding="utf-8"))
                if entry["id"] == path.stem and self._committed(entry):
                    result.append(entry)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return result

    def _path(self, entry: dict) -> Path:
        policy = OutputPolicy.from_dict(entry["policy"])
        variant = entry.get("variant")
        if revision := entry.get("attachment_revision"):
            if entry["stage"] != "sources" or not entry["asset_id"].startswith(
                "source:"
            ):
                raise ValueError("Invalid attachment registration")
            path = policy.attachment_file_path(
                entry["report_id"],
                entry["period"],
                entry["location"],
                entry["asset_id"].removeprefix("source:"),
                revision,
                entry["name"],
                variant=variant,
            )
            directory = policy.directory(
                entry["report_id"],
                entry["period"],
                "sources",
                entry["location"],
                variant=variant,
            )
        else:
            path = policy.file_path(
                entry["report_id"],
                entry["period"],
                entry["stage"],
                entry["name"],
                entry["location"],
                variant=variant,
            )
            directory = path.parent
        if path != Path(entry["path"]):
            raise ValueError(
                "Artifact path does not match its registered output policy"
            )
        if (directory / MARKER).exists():
            check_directory(
                self.sandbox,
                directory,
                output_identity(
                    entry["report_id"],
                    entry["location"],
                    entry["period"],
                    entry["stage"],
                    variant,
                ),
                set(),
            )
        return path

    def publish_attachment(
        self,
        policy,
        report,
        period,
        location,
        source,
        launch_id,
        revision,
        path,
        metadata,
        *,
        variant: str | None = None,
    ) -> None:
        if not isinstance(launch_id, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,128}", launch_id
        ):
            raise ValueError("Invalid originating report run")
        record = {
            "id": revision,
            "policy": policy.as_dict(),
            "report_id": report,
            "period": period,
            "location": location,
            "asset_id": f"source:{source}",
            "run_id": launch_id,
            "stage": "sources",
            "name": path.name,
            "path": str(path),
            "published_at": time.time_ns(),
            "attachment_revision": revision,
            "artifact_type": path.suffix.lower()[1:],
            **({"variant": variant} if variant is not None else {}),
            **{
                key: metadata[key]
                for key in (
                    "source_origin",
                    "email_archive_path",
                    "email_received_at",
                    "mail_source",
                    "mail_revision",
                    "attachment_settings_hash",
                    "fallback_location",
                    "cached",
                )
                if key in metadata
            },
        }
        if not self._path(record).is_file():
            raise FileNotFoundError("Attachment is unavailable for publication")
        exact_path(self.folder)
        record["sha256"] = checksum(path)
        self._register([record])

    def attachment_records(
        self,
        report: str,
        period: str,
        location: str,
        source: str,
        *,
        variant: str | None = None,
    ) -> list[dict]:
        validate_identity(report, period, location)
        matches = [
            entry
            for entry in self.entries()
            if entry.get("attachment_revision")
            and entry.get("variant") == variant
            and (
                entry["report_id"],
                entry["period"],
                entry["location"],
                entry["asset_id"],
            )
            == (report, period, location, f"source:{source}")
        ]
        if not matches:
            raise FileNotFoundError(f"Run Outlook Attachment {source!r} first")
        return sorted(
            matches, key=lambda item: (item["published_at"], item["id"]), reverse=True
        )

    def attachment(
        self,
        report,
        period,
        location,
        source,
        filename=None,
        *,
        variant: str | None = None,
    ) -> Path:
        latest = self.attachment_records(
            report, period, location, source, variant=variant
        )[0]
        if filename is not None and latest["name"].casefold() != filename.casefold():
            raise FileNotFoundError(f"Run Outlook Attachment {source!r} first")
        return self.download(latest["id"])

    def publish(
        self,
        policy: OutputPolicy,
        report: str,
        period: str,
        location: str,
        asset_id: str,
        launch_id: str,
        files: list[tuple[str, Path]],
        *,
        published_at: int | None = None,
        report_fingerprint: str | None = None,
        partial: bool = False,
        mail_digest: str | None = None,
        mail_revision: str | None = None,
        mail_files: dict[str, str] | None = None,
        source_origin: str | None = None,
        cached: bool = False,
        email_received_at: str | None = None,
        variant: str | None = None,
    ) -> list[dict]:
        validate_identity(report, period, location)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", launch_id):
            raise ValueError("Invalid originating report run")
        records: list[dict] = []
        when = published_at if published_at is not None else time.time_ns()
        for stage, path in files:
            expected = policy.file_path(
                report, period, stage, path.name, location, variant=variant
            )
            if path != expected:
                raise ValueError(
                    "Only files published under the run's output policy can be registered"
                )
            if not path.is_file():
                raise FileNotFoundError(f"Published workbook is unavailable: {path}")
            if mail_digest is not None and (
                stage != "sources"
                or not asset_id.startswith("source:")
                or path.suffix.lower() != ".msg"
                or not re.fullmatch(r"[a-f0-9]{64}", mail_digest)
            ):
                raise ValueError("Invalid Outlook Mail publication")
            mail_info = {}
            if mail_files is not None:
                if (
                    stage != "sources"
                    or not asset_id.startswith("source:")
                    or path.name not in mail_files
                    or path.suffix not in {".json", ".html"}
                    or source_origin not in {"outlook", "manual_msg"}
                    or not mail_revision
                    or not re.fullmatch("[0-9a-f]{32}", mail_revision)
                ):
                    raise ValueError("Invalid Outlook Mail registration")
                mail_info = {
                    "mail_role": "metadata" if path.suffix == ".json" else "body",
                    "source_origin": source_origin,
                    "cached": cached,
                }
                if email_received_at:
                    mail_info["email_received_at"] = email_received_at
            digest = checksum(path)
            expected_digest = report_fingerprint if stage == "reports" else mail_digest
            if mail_files is not None:
                expected_digest = mail_files[path.name]
            if expected_digest is not None and digest != expected_digest:
                raise ValueError("Published file changed before registration")
            records.append(
                {
                    "id": uuid4().hex,
                    "sha256": digest,
                    **({"mail_revision": mail_revision} if mail_revision else {}),
                    "policy": policy.as_dict(),
                    "report_id": report,
                    "period": period,
                    "location": location,
                    "asset_id": asset_id,
                    "run_id": launch_id,
                    "stage": stage,
                    "name": path.name,
                    **({"partial": True} if partial and stage == "reports" else {}),
                    "artifact_type": "mail"
                    if mail_digest or mail_info.get("mail_role") == "metadata"
                    else path.suffix.lower()[1:],
                    **mail_info,
                    **(
                        {"mail_digest": mail_digest, "source_origin": "outlook"}
                        if mail_digest
                        else {}
                    ),
                    "path": str(path),
                    "published_at": when,
                    **({"variant": variant} if variant is not None else {}),
                    **(
                        {"fingerprint": report_fingerprint}
                        if stage == "reports" and report_fingerprint
                        else {}
                    ),
                }
            )
        exact_path(self.folder)
        known = {path for _stage, path in files}
        if any(not (path.parent / MARKER).exists() for _stage, path in files):
            known.update(Path(entry["path"]) for entry in self.entries())
        for stage, path in files:
            claim_directory(
                self.sandbox,
                path.parent,
                output_identity(report, location, period, stage, variant),
                known,
            )
        self._register(records)
        return records

    def _register(self, records: list[dict]) -> None:
        with publication_transaction() as transaction:
            # Readers ignore a multi-file or mail registration until its last write.
            group = (
                uuid4().hex
                if len(records) > 1
                or any(r.get("mail_digest") or r.get("mail_role") for r in records)
                else None
            )
            if group:
                marker = exact_path(self.folder / "committed" / group)
                transaction.commits.callback(atomic_text, marker, group)
            for record in records:
                if group:
                    record["publication_group"] = group
                receipt = self.folder / (record["id"] + ".json")
                transaction.rollback.callback(receipt.unlink, missing_ok=True)
                atomic_text(receipt, json.dumps(record))

    def registration(self, artifact_id: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}", artifact_id):
            raise FileNotFoundError("File not found")
        file = self.folder / (artifact_id + ".json")
        exact_path(file)
        entry = json.loads(file.read_text(encoding="utf-8"))
        if entry["id"] != artifact_id or not self._committed(entry):
            raise ValueError("Invalid artifact registration")
        return entry

    @staticmethod
    def _current_ids(entries: list[dict]) -> set[str]:
        # A new filename retires the asset's previous output. A different
        # asset can also take ownership of the very same destination.
        slots = {}
        paths = {}
        versions = set()
        for item in sorted(entries, key=lambda e: (e["published_at"], e["id"])):
            paths[Path(item["path"])] = item["id"]
            if item.get("attachment_revision"):
                versions.add(item["id"])
            else:
                slot = (
                    item["report_id"],
                    item["location"],
                    item["period"],
                    item.get("variant"),
                    item["stage"],
                    item["asset_id"],
                    item.get("partial", False),
                )
                # The JSON and optional HTML belong to one replaceable publication.
                group = item.get("publication_group", item["id"])
                if slot not in slots or slots[slot][0] != group:
                    slots[slot] = (group, set())
                slots[slot][1].add(item["id"])
        for _, ids in slots.values():
            versions.update(ids)
        return versions & set(paths.values())

    def _download_target(
        self, entry: dict, current: set[str]
    ) -> tuple[Path, str | None]:
        if entry["id"] not in current:
            raise FileNotFoundError("This publication was replaced by a newer output")
        path = self._path(entry)
        if not path.is_file():
            raise FileNotFoundError(f"Published file is unavailable: {path}")
        expected = entry.get(
            "sha256", entry.get("mail_digest", entry.get("fingerprint"))
        )
        if entry.get("mail_role") and not expected:
            raise FileNotFoundError("Missing Outlook capture checksum")
        if (
            entry.get("artifact_type") == "mail"
            and not entry.get("mail_role")
            and (not expected or expected != entry.get("mail_digest"))
        ):
            raise FileNotFoundError("Missing or inconsistent Outlook message checksum")
        return path, expected

    def download_target(self, artifact_id: str) -> tuple[Path, str | None]:
        """The caller must check the digest on the opened stream before serving it."""
        return self._download_target(
            self.registration(artifact_id), self._current_ids(self.entries())
        )

    def _verified_path(self, entry: dict, current: set[str]) -> Path:
        path, expected = self._download_target(entry, current)
        if expected is not None and checksum(path) != expected:
            raise FileNotFoundError(
                f"Published file was replaced or is corrupt: {path}"
            )
        return path

    def download(self, artifact_id: str) -> Path:
        return self._verified_path(
            self.registration(artifact_id), self._current_ids(self.entries())
        )

    def legacy(self, report: str, period: str, location: str) -> list[dict]:
        validate_identity(report, period, location)
        base = self.sandbox / "resources"
        scope = base / "shared" if location == "shared" else base
        result = []
        for stage in STAGES:
            for path in sorted((scope / report / stage / period).glob("*.xlsx")):
                if path.name.startswith((".", "~$")):
                    continue
                try:
                    exact_path(path)
                    if not path.is_file():
                        continue
                    size = path.stat().st_size
                except (OSError, ValueError):
                    continue
                result.append(
                    {
                        "name": path.name,
                        "stage": stage,
                        "path": str(path.relative_to(self.sandbox)),
                        "url": "/files/" + quote(path.relative_to(base).as_posix()),
                        "size": size,
                        "available": True,
                        "legacy": True,
                    }
                )
        return result

    def outputs(
        self,
        report: str,
        period: str,
        location: str = "local",
        run_id: str | None = None,
        *,
        variant: str | None = None,
    ) -> list[dict]:
        validate_identity(report, period, location)
        if variant is not None:
            variant_segment(variant)
        if run_id is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", run_id):
            raise ValueError("Invalid report run")
        entries = self.entries()
        current = self._current_ids(entries)
        latest = {}
        registered = set()
        for entry in sorted(
            entries, key=lambda item: (item["published_at"], item["id"])
        ):
            if (entry["report_id"], entry["period"], entry["location"]) != (
                report,
                period,
                location,
            ):
                continue
            if run_id is not None and entry["run_id"] != run_id:
                continue
            if (run_id is None or variant is not None) and entry.get(
                "variant"
            ) != variant:
                continue
            registered.add((entry["stage"], entry["name"].casefold()))
            if run_id is None and entry["id"] not in current:
                continue
            latest[
                (
                    entry["stage"],
                    entry["asset_id"],
                    entry.get("variant"),
                    entry.get("mail_role"),
                    entry.get("partial", False),
                )
            ] = entry
        files = []
        for entry in latest.values():
            available, size = False, 0
            try:
                path = self._verified_path(entry, current)
                size = path.stat().st_size
                available = True
            except (OSError, ValueError):
                pass
            files.append(
                {
                    **{
                        key: entry[key]
                        for key in (
                            "id",
                            "name",
                            "stage",
                            "path",
                            "asset_id",
                            "run_id",
                            "published_at",
                        )
                    },
                    **{
                        key: entry[key]
                        for key in (
                            "artifact_type",
                            "partial",
                            "mail_role",
                            "fallback_location",
                            "mail_revision",
                            "mail_source",
                            "cached",
                            "attachment_revision",
                            "source_origin",
                            "email_archive_path",
                            "email_received_at",
                            "variant",
                        )
                        if key in entry
                    },
                    "url": "/api/output-files/" + entry["id"],
                    "size": size,
                    "available": available,
                }
            )
        if run_id is None and variant is None:
            files.extend(
                file
                for file in self.legacy(report, period, location)
                if (file["stage"], file["name"].casefold()) not in registered
            )
        return sorted(
            files, key=lambda file: (STAGES.index(file["stage"]), file["name"])
        )

    def type_record(self, launch_id: str, stage: str, name: str) -> Path:
        """Keep the exact dynamic result available for journal reconciliation."""
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", launch_id)
            or stage not in {"sources", "processed"}
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
        ):
            raise ValueError("Invalid publication identity")
        return exact_path(
            self.sandbox / "state" / "artifact-types" / launch_id / stage / name
        )

    def _recorded_type(self, launch_id: str, stage: str, name: str) -> str | None:
        try:
            actual = self.type_record(launch_id, stage, name).read_text(
                encoding="ascii"
            )
        except (OSError, ValueError):
            return None
        return actual if re.fullmatch("[a-z0-9]+", actual) else None

    def published_file(
        self, workspace: "ReportWorkspace", asset_id: str, stage: str
    ) -> Artifact:
        """Resolve the run's receipt, or the latest publication for a partial rerun."""
        all_entries = self.entries()
        entries = [
            item
            for item in all_entries
            if (
                item["report_id"],
                item["period"],
                item["location"],
                item.get("variant"),
                item["stage"],
            )
            == (
                workspace.report_name,
                workspace.period.key,
                workspace.report_location,
                workspace.storage_variant,
                stage,
            )
            and not item.get("attachment_revision")
            and item.get("mail_role") != "body"
        ]
        candidates = [item for item in entries if item["asset_id"] == asset_id]
        if not candidates:
            raise FileNotFoundError(
                f"Run {asset_id!r} first; no published artifact for this period"
            )
        latest = max(
            candidates,
            key=lambda item: (
                item["run_id"] == workspace.launch_id,
                item["published_at"],
                item["id"],
            ),
        )
        if latest.get("partial"):
            raise ValueError(
                f"Run {asset_id!r} successfully with complete inputs before using its workbook"
            )
        path = self._verified_path(latest, self._current_ids(all_entries))
        actual = latest.get("artifact_type", path.suffix.lower()[1:])
        if (
            actual == "mail"
            and stage == "sources"
            and (
                path.suffix.lower() == ".msg"
                or (path.suffix == ".json" and latest.get("mail_role") == "metadata")
            )
        ):
            return Artifact("mail", path)
        if actual != path.suffix.lower()[1:]:
            raise ValueError(f"Published type {actual!r} disagrees with {path.name!r}")
        return Artifact(actual, path)

    def source(
        self,
        report: str,
        period: str,
        location: str,
        name: str,
        filename: str | None = None,
        *,
        variant: str | None = None,
    ) -> Path | None:
        validate_identity(report, period, location)
        filename = validate_source_filename(filename or name + ".xlsx")
        all_entries = self.entries()
        entries = [
            entry
            for entry in all_entries
            if not entry.get("attachment_revision")
            and entry.get("variant") == variant
            and (
                entry["report_id"],
                entry["period"],
                entry["location"],
                entry["stage"],
                entry["name"].casefold(),
            )
            == (report, period, location, "sources", filename.casefold())
        ]
        sources = [entry for entry in entries if entry["asset_id"] == "source:" + name]
        if sources:
            latest = max(
                sources, key=lambda entry: (entry["published_at"], entry["id"])
            )
            owner = max(
                (
                    entry
                    for entry in entries
                    if Path(entry["path"]) == Path(latest["path"])
                ),
                key=lambda entry: (entry["published_at"], entry["id"]),
            )
            if owner["asset_id"] != "source:" + name:
                raise FileNotFoundError(
                    f"Fetch source {name!r} first; its previous path was republished by another asset"
                )
            return self._verified_path(latest, self._current_ids(all_entries))
        if entries or variant is not None:
            return None  # A direct-path snapshot is not a named source fetch.
        if filename.casefold() != (name + ".xlsx").casefold():
            return None  # A custom name requires a registered named-source fetch.
        for file in self.legacy(report, period, location):
            if (
                file["stage"] == "sources"
                and file["name"].casefold() == filename.casefold()
            ):
                return self.sandbox / file["path"]
        return None

    def reconcile_all(self, entries: list[dict]) -> None:
        known: dict[str, set[tuple[str, str, str]]] = {}
        owned = set()
        for item in self.entries():
            owned.add(Path(item["path"]))
            known.setdefault(item["run_id"], set()).add(
                (item["asset_id"], item["stage"], item["name"])
            )
        for entry in sorted(entries, key=lambda item: item["created_at"], reverse=True):
            self.reconcile(entry, known=known.get(entry["id"], set()), owned=owned)

    def reconcile(
        self,
        entry: dict,
        *,
        known: set[tuple[str, str, str]] | None = None,
        owned: set[Path] | None = None,
    ) -> None:
        """Recover missing receipts from durable successful native asset results."""
        if not entry.get("output_policy"):
            return  # Older runs are discovered by the resources adapter.
        if known is None or owned is None:
            records = self.entries()
            owned = {Path(item["path"]) for item in records}
            known = {
                (item["asset_id"], item["stage"], item["name"])
                for item in records
                if item["run_id"] == entry["id"]
            }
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
                            self.type_record(entry["id"], "sources", source_name)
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
                    if actual := self._recorded_type(entry["id"], "processed", asset):
                        outputs.append(("processed", f"{asset}.{actual}"))
            for stage, filename in outputs:
                if (asset, stage, filename) in known:
                    continue
                missing.append((asset, stage, filename))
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
                "_shared"
                if asset in entry.get("shared_assets", ())
                else entry.get("variant")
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
                                for item in self.entries()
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
                    self.publish(
                        policy,
                        entry["report_id"],
                        entry["month"],
                        entry["report_location"],
                        asset,
                        entry["id"],
                        [(stage, path)],
                        published_at=when,
                        partial=bool(
                            entry.get("publications", {}).get(asset, {}).get("partial")
                        ),
                        variant=variant,
                    )
                    owned.add(path)
            except (OSError, ValueError):
                continue
