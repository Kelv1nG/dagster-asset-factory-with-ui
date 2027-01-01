"""Lookup and reuse of published files through the Workbench artifact store."""

import re
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote

from report_workbench.domain.artifacts import Artifact
from report_workbench.domain.report_graph import source_asset_id
from report_workbench.domain.variants import variant_segment
from report_workbench.outputs import reconciliation
from report_workbench.outputs.layout import (
    STAGES,
    exact_path,
    validate_identity,
    validate_source_filename,
)
from report_workbench.outputs.registration import ArtifactRegistry
from report_workbench.outputs.verification import (
    current_ids,
    download_target,
    verified_path,
)

if TYPE_CHECKING:
    from report_workbench.execution.context import ReportWorkspace


class ArtifactStore(ArtifactRegistry):
    """Public interface for publication, verified reads and journal recovery."""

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
        asset_id = source_asset_id(source)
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
            == (report, period, location, asset_id)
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

    def download_target(self, artifact_id: str) -> tuple[Path, str | None]:
        """The caller must check the digest on the opened stream before serving it."""
        return download_target(
            self.sandbox, self.registration(artifact_id), current_ids(self.entries())
        )

    def download(self, artifact_id: str) -> Path:
        return verified_path(
            self.sandbox, self.registration(artifact_id), current_ids(self.entries())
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
        current = current_ids(entries)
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
                path = verified_path(self.sandbox, entry, current)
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
        path = verified_path(self.sandbox, latest, current_ids(all_entries))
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
        asset_id = source_asset_id(name)
        sources = [entry for entry in entries if entry["asset_id"] == asset_id]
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
            if owner["asset_id"] != asset_id:
                raise FileNotFoundError(
                    f"Fetch source {name!r} first; its previous path was republished by another asset"
                )
            return verified_path(self.sandbox, latest, current_ids(all_entries))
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
        reconciliation.reconcile_all(self, entries)

    def reconcile(
        self,
        entry: dict,
        *,
        known: set[tuple[str, str, str]] | None = None,
        owned: set[Path] | None = None,
    ) -> None:
        reconciliation.reconcile(self, entry, known=known, owned=owned)
