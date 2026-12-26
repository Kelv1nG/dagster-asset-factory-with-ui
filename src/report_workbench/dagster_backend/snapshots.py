"""Immutable report revisions shared by native run workers and their code location."""

import hashlib
import json
import shutil
import threading
from pathlib import Path
from uuid import uuid4

from report_workbench.dagster_backend.models import PreparedReport
from report_workbench.outputs.layout import OutputPolicy, effective_output_policy
from report_workbench.reports.library import (
    ReportConflict,
    ReportLibrary,
    copy_bundle,
    write_configuration,
)
from report_workbench.runtime.filesystem import atomic_text, reference_path

# Include the generated definition format in the cache key. Older snapshots
# can still reference the former component package for an unchanged report.
SNAPSHOT_SCHEMA = 2

REPORT_LOADER = """from pathlib import Path
from report_workbench.dagster_backend.definitions import load_definitions
defs = load_definitions(Path(__file__).with_name("active.json"))
"""


class SnapshotCatalog:
    def __init__(self, root: Path, library: ReportLibrary):
        self.root = root.resolve()
        self.library = library
        self.folder = self.root / "execution"
        self.lock = threading.RLock()

    def prepare(
        self,
        report_id: str,
        location: str,
        revision: str,
        *,
        output_policy: OutputPolicy | None = None,
    ) -> PreparedReport:
        with self.lock:
            data = self.library.read(report_id, location)
            if data["revision"] != revision:
                raise ReportConflict(
                    "The report changed before the run started. Reload and try again."
                )
            source = self.library.folder(report_id, location).resolve()
            config = data["configuration"]
            policy = (
                output_policy
                or effective_output_policy(
                    self.root, self.library.settings, config.get("output_storage")
                )
            ).as_dict()
            identity_values = [
                SNAPSHOT_SCHEMA,
                report_id,
                location,
                str(source),
                revision,
                policy,
            ]
            addons_digest = self.library.addons.digest
            if addons_digest is not None:
                identity_values.append(addons_digest)
            identity = json.dumps(identity_values, sort_keys=True)
            snapshot_id = hashlib.sha256(identity.encode()).hexdigest()
            cache = self.folder / "snapshots"
            cache.mkdir(parents=True, exist_ok=True)
            # Keep dbt/model paths below Windows' common path-length limits;
            # retain and verify the complete digest in the descriptor.
            destination = cache / snapshot_id[:24]
            keys = tuple(
                [
                    (report_id, "sources", name)
                    for name in sorted(config.get("sources", {}))
                ]
                + [(report_id, name) for name in sorted(config["steps"])]
            )
            prepared = PreparedReport(
                snapshot_id,
                destination / "report",
                report_id,
                location,
                revision,
                keys,
                policy,
                addons_digest,
            )
            if destination.is_dir():
                existing = json.loads(
                    (destination / "descriptor.json").read_text(encoding="utf-8")
                )
                if existing["snapshot_id"] != snapshot_id:
                    raise ValueError("Report snapshot cache identity collision")
                return prepared
            staging = cache / (".s-" + uuid4().hex[:12])
            try:
                copied = copy_bundle(source, staging / "report", data, revision)
                if copied.get("output_storage") is not None:
                    copied["storage_path"] = None
                # Definitions and templates are immutable; source workbooks are
                # read afresh on a rerun, including sources inside the bundle.
                for name, settings in config.get("sources", {}).items():
                    if settings.get("path") is not None:
                        copied["sources"][name]["path"] = str(
                            reference_path(source, settings["path"])
                        )
                for name, step in config["steps"].items():
                    if step["type"] == "excel_table" and step.get("source_path"):
                        copied["steps"][name]["source_path"] = str(
                            reference_path(source, step["source_path"])
                        )
                write_configuration(staging / "report", copied)
                descriptor = self.descriptor(prepared)
                atomic_text(staging / "descriptor.json", json.dumps(descriptor))
                staging.rename(destination)
            finally:
                if staging.exists():
                    assert staging.resolve().is_relative_to(cache.resolve())
                    shutil.rmtree(staging)
            return prepared

    @staticmethod
    def descriptor(prepared: PreparedReport) -> dict:
        return {
            "schema": SNAPSHOT_SCHEMA,
            "snapshot_id": prepared.snapshot_id,
            "snapshot_path": str(prepared.snapshot_path),
            "report_id": prepared.report_id,
            "location": prepared.location,
            "revision": prepared.revision,
            "asset_keys": prepared.asset_keys,
            "output_policy": prepared.output_policy,
            "addons_digest": prepared.addons_digest,
        }

    def activate(self, prepared: PreparedReport) -> None:
        # ExecutionService serializes activation against live/uncertain runs.
        with self.lock:
            if not prepared.snapshot_path.is_relative_to(self.folder / "snapshots"):
                raise ValueError("Invalid report snapshot")
            atomic_text(
                self.folder / "active.json", json.dumps(self.descriptor(prepared))
            )
            atomic_text(self.folder / "code_location.py", REPORT_LOADER)
