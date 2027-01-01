"""Validate publication metadata and register files in the asset transaction."""

import json
import re
import time
from pathlib import Path
from uuid import uuid4

from report_workbench.domain.report_graph import source_asset_id
from report_workbench.outputs.layout import (
    OutputPolicy,
    exact_path,
    validate_identity,
)
from report_workbench.outputs.ownership import (
    MARKER,
    claim_directory,
    output_identity,
)
from report_workbench.outputs.transactions import checksum, publication_transaction
from report_workbench.outputs.verification import registered_path
from report_workbench.runtime.filesystem import atomic_text


class ArtifactRegistry:
    """Persist committed receipts and the exact result type for each launch."""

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
            "asset_id": source_asset_id(source),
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
        if not registered_path(self.sandbox, record).is_file():
            raise FileNotFoundError("Attachment is unavailable for publication")
        exact_path(self.folder)
        record["sha256"] = checksum(path)
        self._register([record])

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
        source_fingerprint: str | None = None,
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
            if (
                stage == "sources"
                and source_fingerprint is not None
                and digest != source_fingerprint
            ):
                raise ValueError("Published source changed before registration")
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
                if marker.exists():
                    raise FileExistsError("Publication group already exists")
                transaction.rollback.callback(marker.unlink, missing_ok=True)
                transaction.commits.callback(atomic_text, marker, group)
            for record in records:
                if group:
                    record["publication_group"] = group
                receipt = exact_path(self.folder / (record["id"] + ".json"))
                if receipt.exists():
                    raise FileExistsError("Artifact receipt already exists")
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
