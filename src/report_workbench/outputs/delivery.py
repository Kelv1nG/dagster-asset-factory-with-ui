"""Copy a registered Excel report and track delivery separately from rendering."""

import hashlib
import json
import os
import re
import stat
import tempfile
from collections import deque
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import yaml

from report_workbench.domain.filenames import validate_segment
from report_workbench.domain.issues import IssueError, WorkbenchIssue
from report_workbench.domain.periods import ReportPeriod
from report_workbench.domain.variants import variant_segment
from report_workbench.ingestion.sources import source_original_path_templates
from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import (
    STAGES,
    OutputPolicy,
    effective_output_policy,
    exact_path,
    validate_workbook_filename,
)
from report_workbench.outputs.ownership import MARKER
from report_workbench.reports.configuration import path_configuration
from report_workbench.reports.library import ReportLibrary
from report_workbench.reports.period_headers import (
    resolve_raw_period_path,
    resolve_report_filename,
)
from report_workbench.runtime.filesystem import reference_path, write_runtime_state
from report_workbench.runtime.windows_dfs import cached_dfs_targets


def resolve_delivery_path(
    folder: str, period: str, filename: str, *, variant: str | None = None
) -> Path:
    reporting_period = ReportPeriod.parse(period)
    filename = resolve_report_filename(filename, reporting_period, variant=variant)
    path = Path(folder.strip())
    if not path.is_absolute() or path.drive.startswith(("\\\\?\\", "\\\\.\\")):
        raise ValueError("Delivery folder must be an absolute local or network path")
    if path.drive.startswith("\\\\"):
        for segment in path.drive[2:].split("\\"):
            validate_segment(segment, template=True)
    tokens = path.parts[1:]
    for index, segment in enumerate(tokens):
        if segment == "{period}" and index == len(tokens) - 1:
            continue
        validate_segment(segment, template=True)
    result = path.with_name(period) if path.name == "{period}" else path
    if variant is not None:
        result /= variant_segment(variant)
    if len(str(result / filename)) >= 260:
        raise ValueError("Delivery path is too long for the Windows runtime")
    return result / filename


def delivery_destinations(
    config: dict,
    period: str,
    asset_id: str | None,
    *,
    variant: str | None = None,
    asset_ids: tuple[str, ...] | None = None,
) -> dict:
    from report_workbench.reports.publication import (
        partial_filename,
        publication_settings,
    )

    paths = {}
    for name, step in config["steps"].items():
        if (asset_id is not None and name != asset_id) or (
            asset_ids is not None and name not in asset_ids
        ):
            continue
        folder = step.get("delivery_folder")
        if step["type"] != "excel_report" or not folder or not folder.strip():
            continue
        if (
            config.get("storage_path") is not None
            and config.get("output_storage") is None
        ):
            raise ValueError(
                "Set report output storage before enabling delivery for a legacy report"
            )
        path = resolve_delivery_path(
            folder, period, step["output_filename"], variant=variant
        )
        paths[name] = {
            "path": str(path),
            "create_period": Path(folder.strip()).name == "{period}",
        }
        if publication_settings(config, name).delivery == "include_partial":
            paths[name]["partial_path"] = str(
                resolve_delivery_path(
                    folder,
                    period,
                    partial_filename(step["output_filename"]),
                    variant=variant,
                )
            )
    return paths


def _fingerprint(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _mapped_network_folder(drive: str) -> Path | None:
    """Ask Windows for the share independently of any child path resolution."""
    import ctypes
    from ctypes import wintypes

    get_connection = ctypes.WinDLL("mpr").WNetGetConnectionW
    get_connection.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    )
    get_connection.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(261)
    size = wintypes.DWORD(len(buffer))
    result = get_connection(drive, buffer, ctypes.byref(size))
    if result == 234:  # ERROR_MORE_DATA
        raise ValueError(
            "The mapped network folder exceeds the Windows delivery path limit"
        )
    if result != 0:
        return None
    root = Path(buffer.value)
    if not root.is_absolute() or not root.drive.startswith("\\\\"):
        raise ValueError(f"Windows did not return a network share for {drive}")
    return root


def _is_unc_path(path: Path) -> bool:
    return (
        path.is_absolute()
        and path.drive.startswith("\\\\")
        and not path.drive.startswith(("\\\\?\\", "\\\\.\\"))
    )


def _resolved_delivery_path(path: Path, *, strict: bool = False) -> Path:
    resolved = path.resolve(strict=True) if strict else path.resolve()
    value = str(resolved)
    if os.name == "nt" and value.casefold().startswith("\\\\?\\unc\\"):
        ordinary = Path("\\\\" + value[8:])
        # Strip only the UNC spelling prefix, and only if the ordinary
        # spelling will not trim or reinterpret any Windows path component.
        try:
            for part in (*ordinary.drive[2:].split("\\"), *ordinary.parts[1:]):
                validate_segment(part)
        except ValueError:
            return resolved
        if _is_unc_path(ordinary):
            return ordinary
    return resolved


def _check_pinned_delivery_path(path: Path) -> Path:
    resolved = _resolved_delivery_path(path)
    if resolved != path:
        raise ValueError(
            f"Delivery destination {path} changed to {resolved} while copying"
        )
    return path


def _checked_delivery_path(
    path: Path, *, create_period: bool = False, variant: str | None = None
) -> Path:
    if os.name != "nt":
        return exact_path(path)
    if len(path.drive) == 2 and path.drive.endswith(":"):
        share = _mapped_network_folder(path.drive)
        if share is not None:
            path = share.joinpath(*path.parts[1:])
    if not path.drive.startswith("\\\\"):
        return exact_path(path)

    resolved = _resolved_delivery_path(path)
    if not _is_unc_path(resolved):
        raise ValueError(
            f"Delivery path {path} redirects outside the network to {resolved}"
        )
    # A normal UNC alias preserves the path below the share root. Resolve
    # the full workbook first so the Windows client can cache its referrals.
    anchor = Path(path.anchor)
    resolved_anchor = _resolved_delivery_path(anchor)
    share_alias = (
        resolved_anchor / path.relative_to(anchor)
        if _is_unc_path(resolved_anchor)
        else path
    )
    generated_parts = 1 + int(create_period) + int(variant is not None)
    if (
        resolved not in (path, share_alias)
        and not _matches_dfs_target(path, share_alias, resolved, generated_parts)
        and not _matches_delivery_folder(path, resolved, generated_parts)
    ):
        raise ValueError(
            f"Delivery path {path} redirects to {resolved}. "
            "Windows did not confirm that these paths lead to the same delivery folder."
        )
    if len(str(resolved)) >= 260:
        raise ValueError("Delivery path is too long for the Windows runtime")
    return resolved


def _matches_dfs_target(
    path: Path, share_alias: Path, resolved: Path, generated_parts: int
) -> bool:
    pending = deque((path, share_alias))
    seen = set()
    while pending and len(seen) < 64:
        candidate = pending.popleft()
        if candidate == resolved:
            return True
        if candidate in seen:
            continue
        seen.add(candidate)
        # Follow the deepest known referral. Each hop must preserve the
        # remaining folders and filename, including across DFS namespaces.
        for namespace in candidate.parents[generated_parts - 1 :]:
            targets = cached_dfs_targets(namespace)
            if targets:
                suffix = candidate.relative_to(namespace)
                pending.extend(target / suffix for target in targets)
                break
    return False


def _matches_delivery_folder(path: Path, resolved: Path, generated_parts: int) -> bool:
    """Compare the folders Windows opens when a DFS referral is unavailable."""
    if len(resolved.parts) <= generated_parts:
        return False
    if Path(*path.parts[-generated_parts:]) != Path(*resolved.parts[-generated_parts:]):
        return False
    folder = path.parents[generated_parts - 1]
    resolved_folder = resolved.parents[generated_parts - 1]
    try:
        original = folder.stat()
        actual = resolved_folder.stat()
        if not stat.S_ISDIR(original.st_mode) or not stat.S_ISDIR(actual.st_mode):
            return False
        if original.st_dev and original.st_ino and actual.st_dev and actual.st_ino:
            return os.path.samestat(original, actual)
        # If SMB omits the directory IDs, require both existing addresses
        # to resolve to the same canonical folder without guessing a path.
        return all(
            _resolved_delivery_path(candidate, strict=True) == resolved_folder
            for candidate in (folder, resolved_folder)
        )
    except OSError:
        return False


def _is_under(path: Path, directory: Path) -> bool:
    return Path(str(path).casefold()).is_relative_to(Path(str(directory).casefold()))


def _is_managed_stage(
    path: Path, policy: OutputPolicy, report: str, location: str
) -> bool:
    scope = policy.root / "shared" if location == "shared" else policy.root
    if not _is_under(path, scope):
        return False
    relative = Path(str(path).casefold()).relative_to(Path(str(scope).casefold()))
    layout = policy.template.casefold().split("/")
    parts = list(relative.parts)
    stage_index = layout.index("{stage}")

    def matches(parts: list[str]) -> bool:
        if len(parts) < len(layout):
            return False
        for token, segment in zip(layout, parts):
            if token == "{period}":
                try:
                    ReportPeriod.parse(segment.upper())
                except ValueError:
                    return False
            elif token == "{stage}":
                if segment not in STAGES:
                    return False
            elif segment != (report.casefold() if token == "{report}" else token):
                return False
        return True

    # A variant key may itself be a stage name. Check both directory shapes.
    return matches(parts) or matches(parts[:stage_index] + parts[stage_index + 1 :])


def _move_to_new_path(source: Path, destination: Path) -> None:
    if os.name == "nt":
        source.rename(destination)  # Windows rename fails if the destination exists.
    else:
        os.link(source, destination)
        source.unlink()


def _public_receipt(receipt: dict) -> dict:
    """Keep the error string for older clients without returning OS diagnostics."""
    if issue := receipt.get("issue"):
        return {**receipt, "error": issue["message"]}
    return receipt


def _delivery_issue(error: Exception) -> WorkbenchIssue:
    if isinstance(error, IssueError):
        return error.issue
    if isinstance(error, PermissionError):
        return WorkbenchIssue(
            "delivery.access_denied",
            "Delivery access denied",
            "Workbench could not read or replace the workbook.",
            "Close any open copies and check write access to the delivery folder, then retry delivery.",
            severity="warning",
            retryable=True,
        )
    return WorkbenchIssue(
        "delivery.failed",
        "Delivery incomplete",
        "The report was generated but could not be copied.",
        "Check that the published file is available and the destination is writable before retrying delivery.",
        severity="warning",
        retryable=True,
    )


class DeliveryStore:
    def __init__(self, sandbox: Path):
        self.sandbox = sandbox
        self.folder = sandbox / "state" / "report-deliveries"

    def _receipt_path(self, launch_id: str, asset_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{32}", launch_id) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", asset_id
        ):
            raise ValueError("Invalid report delivery identifier")
        return exact_path(self.folder / launch_id / (asset_id + ".json"))

    def _read(self, launch_id: str, asset_id: str) -> dict | None:
        try:
            return json.loads(
                self._receipt_path(launch_id, asset_id).read_text(encoding="utf-8")
            )
        except FileNotFoundError:
            return None

    def _write(self, receipt: dict) -> None:
        write_runtime_state(
            self._receipt_path(receipt["run_id"], receipt["asset_id"]),
            json.dumps(receipt),
        )

    def delivered_path(
        self, artifact: dict, *, check_filesystem: bool = True
    ) -> Path | None:
        if artifact["stage"] != "reports" or not re.fullmatch(
            r"[a-f0-9]{32}", artifact["run_id"]
        ):
            return None
        receipt = self._read(artifact["run_id"], artifact["asset_id"])
        if (
            not receipt
            or receipt["status"] != "delivered"
            or receipt["artifact_id"] != artifact["id"]
        ):
            return None
        path = Path(receipt["path"])
        if (
            not path.is_absolute()
            or path.drive.startswith(("\\\\?\\", "\\\\.\\"))
            or validate_workbook_filename(path.name) != artifact["name"]
        ):
            raise ValueError("Invalid delivered workbook path")
        if not check_filesystem:
            return path
        path = _check_pinned_delivery_path(path)
        if (
            not receipt.get("fingerprint")
            or _fingerprint(path) != receipt["fingerprint"]
        ):
            return None
        return path

    def statuses(self, launch_id: str, plans: dict, *, terminal: bool) -> list[dict]:
        results = []
        published = None
        for name, plan in plans.items():
            receipt = self._read(launch_id, name)
            if receipt is None:
                if not terminal:
                    results.append(
                        {"asset_id": name, "path": plan["path"], "status": "pending"}
                    )
                    continue
                if published is None:
                    published = self._published_reports(launch_id)
                if name not in published:
                    continue  # No rendered workbook reached the delivery step.
                if published[name].get("partial") and not plan.get("partial_path"):
                    continue
                receipt = self._registered_delivery(published[name], plan)
            status = receipt["status"]
            if terminal and status == "copying":
                status = "interrupted"
            results.append(
                {
                    "asset_id": name,
                    "path": receipt["path"],
                    "status": status,
                    "error": _public_receipt(receipt).get("error"),
                    **({"issue": receipt["issue"]} if receipt.get("issue") else {}),
                }
            )
        return results

    def _published_reports(self, launch_id: str) -> dict:
        return {
            record["asset_id"]: record
            for record in ArtifactStore(self.sandbox).entries()
            if record["run_id"] == launch_id and record["stage"] == "reports"
        }

    def _delivered(self, destination: Path) -> list[dict]:
        entries = []
        for file in exact_path(self.folder).glob("*/*.json"):
            try:
                record = self._read(file.parent.name, file.stem)
            except (OSError, ValueError):
                continue
            if (
                record
                and record["status"] == "delivered"
                and record["path"].casefold() == str(destination).casefold()
            ):
                entries.append(record)
        return entries

    def _check_destination(self, destination: Path, period: str) -> None:
        library = ReportLibrary(self.sandbox)
        protected = [
            self.sandbox / part
            for part in (
                "reports",
                "resources",
                "workspaces",
                "state",
                "runs",
                "execution",
            )
        ]
        roots = [("local", library.local)]
        if shared_path := library.settings.get("shared_reports_path"):
            shared = Path(shared_path)
            roots.append(("shared", shared))
            protected.append(shared)
        if any(_is_under(destination, path.resolve()) for path in protected):
            raise ValueError(
                "Delivery destination overlaps a report definition or app runtime folder"
            )
        if any((parent / MARKER).exists() for parent in destination.parents):
            raise ValueError("Choose a destination outside the managed output folders")
        for artifact in ArtifactStore(self.sandbox).entries():
            if _is_under(destination, Path(artifact["path"]).parent):
                raise ValueError(
                    "Choose a destination outside the managed output folders"
                )
        delivery_period = ReportPeriod.parse(period)
        for location, root in roots:
            for definition in root.glob("*/defs.yaml"):
                config, _ = path_configuration(definition.parent)
                reporting_period = ReportPeriod.containing(
                    delivery_period.start, config.get("period_type", "monthly")
                )
                policy = effective_output_policy(
                    self.sandbox,
                    library.settings,
                    config.get("output_storage"),
                    check_filesystem=False,
                )
                if _is_managed_stage(
                    destination, policy, config["report_id"], location
                ):
                    raise ValueError(
                        "Choose a destination outside the managed output folders"
                    )
                variants = config.get("variants") or [None]
                originals = [
                    resolve_raw_period_path(
                        source["path"], reporting_period, variant=variant
                    )
                    for source in config.get("sources", {}).values()
                    if source.get("path") is not None
                    for variant in variants
                ]
                protected_fallbacks = {
                    os.path.normpath(
                        resolve_raw_period_path(path, reporting_period, variant=variant)
                    ).casefold()
                    for source in config.get("sources", {}).values()
                    if source.get("attachment")
                    for path in source_original_path_templates(source)
                    for variant in variants
                }
                for step in config["steps"].values():
                    if step["type"] == "excel_table" and step.get("source_path"):
                        originals.extend(
                            resolve_raw_period_path(
                                step["source_path"], reporting_period, variant=variant
                            )
                            for variant in variants
                        )
                    elif step["type"] == "excel_report" and step.get("template_path"):
                        originals.append(step["template_path"])
                if str(destination).casefold() in protected_fallbacks or any(
                    str(reference_path(definition.parent, value)).casefold()
                    == str(destination).casefold()
                    for value in originals
                ):
                    raise ValueError(
                        "Delivery destination overlaps an original workbook or template"
                    )

    def deliver(
        self,
        artifact: dict,
        destination: Path,
        *,
        create_period: bool = False,
        partial_path: str | None = None,
    ) -> dict:
        if artifact["stage"] != "reports":
            raise ValueError("Only a completed Excel report can be delivered")
        return self._attempt(
            self._registered_delivery(
                artifact,
                {
                    "path": str(destination),
                    "create_period": create_period,
                    "partial_path": partial_path,
                },
            )
        )

    @staticmethod
    def _registered_delivery(artifact: dict, plan: dict) -> dict:
        destination = plan["path"]
        if artifact.get("partial"):
            destination = plan.get("partial_path")
            if not destination or Path(destination).name != artifact["name"]:
                raise ValueError("Partial delivery was not enabled for this workbook")
        return {
            **{
                key: artifact[key]
                for key in ("run_id", "asset_id", "report_id", "location", "period")
            },
            "artifact_id": artifact["id"],
            "path": destination,
            "create_period": plan["create_period"],
            **(
                {"variant": artifact["variant"]}
                if artifact.get("variant") is not None
                else {}
            ),
            "fingerprint": artifact.get("fingerprint"),
            "created_at": artifact["published_at"],
            "status": "copying",
        }

    def retry(self, launch_id: str, asset_id: str) -> dict:
        receipt = self._read(launch_id, asset_id)
        if receipt is None:
            journal = self.sandbox / "runs" / (launch_id + ".json")
            entry = json.loads(exact_path(journal).read_text(encoding="utf-8"))
            plan = entry.get("delivery_plans", {}).get(asset_id)
            artifact = self._published_reports(launch_id).get(asset_id)
            if plan and artifact:
                receipt = self._registered_delivery(artifact, plan)
        if not receipt or receipt["status"] not in {"failed", "copying"}:
            raise ValueError("There is no failed or interrupted delivery to retry")
        if receipt["fingerprint"] is None:
            raise ValueError(
                "The original workbook could not be verified. Run the report again to deliver it."
            )
        try:
            source = ArtifactStore(self.sandbox).download(receipt["artifact_id"])
        except FileNotFoundError as error:
            raise ValueError(
                "The workbook from this run is unavailable or has been replaced"
            ) from error
        if _fingerprint(source) != receipt["fingerprint"]:
            raise ValueError("The workbook from this run has been replaced")
        return _public_receipt(self._attempt(receipt))

    def _attempt(self, receipt: dict) -> dict:
        receipt = {**receipt, "status": "copying", "error": None}
        receipt.pop("issue", None)
        self._write(receipt)
        try:
            source = ArtifactStore(self.sandbox).download(receipt["artifact_id"])
            if receipt["fingerprint"] is None:
                receipt["fingerprint"] = _fingerprint(source)
                self._write(receipt)
            self._copy(receipt, source)
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
            issue = _delivery_issue(error)
            receipt.update(status="failed", error=str(error), issue=asdict(issue))
        else:
            receipt["status"] = "delivered"
        self._write(receipt)
        return receipt

    def _copy(self, receipt: dict, source: Path) -> None:
        variant = receipt.get("variant")
        destination = _checked_delivery_path(
            Path(receipt["path"]),
            create_period=receipt["create_period"],
            **({"variant": variant} if variant is not None else {}),
        )
        if str(destination) != receipt["path"]:
            # Persist the share now so retry uses this destination even if
            # the Windows drive letter is reassigned after the first attempt.
            receipt["path"] = str(destination)
            self._write(receipt)
        folder = destination.parent
        self._check_destination(destination, receipt["period"])
        if (
            variant is not None
            and folder.name.casefold() != variant_segment(variant).casefold()
        ):
            raise ValueError("Delivery path does not match its variant")
        generated_count = int(receipt["create_period"]) + int(variant is not None)
        if generated_count:
            base = folder.parents[generated_count - 1]
            if base.is_dir():
                for child in reversed(destination.parents[:generated_count]):
                    child.mkdir(exist_ok=True)
        if not folder.is_dir():
            raise IssueError(
                f"Delivery folder is unavailable: {folder}",
                WorkbenchIssue(
                    "delivery.folder",
                    "Delivery folder unavailable",
                    "The destination folder could not be reached.",
                    "Check the shared folder and network connection, then retry delivery.",
                    severity="warning",
                    retryable=True,
                ),
            )
        if receipt.get("backup_name") and self._recover_replacement(
            receipt, destination
        ):
            return
        previous = max(
            self._delivered(destination),
            key=lambda item: item["created_at"],
            default=None,
        )
        if previous is not None and previous["created_at"] > receipt["created_at"]:
            raise ValueError("A newer delivery already uses this destination")
        owns_file = previous is not None and all(
            previous.get(key) == receipt.get(key)
            for key in ("report_id", "location", "asset_id", "period", "variant")
        )
        with tempfile.NamedTemporaryFile(
            dir=folder, prefix=".delivery-", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            try:
                with source.open("rb") as workbook:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: workbook.read(1024 * 1024), b""):
                        stream.write(chunk)
                        digest.update(chunk)
            except BaseException:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            if digest.hexdigest() != receipt["fingerprint"]:
                raise ValueError(
                    "The workbook was replaced while delivery was starting"
                )
            _check_pinned_delivery_path(destination)
            if destination.exists():
                if (
                    not owns_file
                    or _fingerprint(destination) != previous["fingerprint"]
                ):
                    raise IssueError(
                        f"Delivery would overwrite an existing workbook: {destination}",
                        WorkbenchIssue(
                            "delivery.conflict",
                            "Existing workbook protected",
                            "The destination contains a workbook that cannot be safely replaced.",
                            "Review the existing copy or choose a different destination for the next run.",
                            severity="warning",
                        ),
                    )
                self._replace(receipt, temporary, destination, previous["fingerprint"])
            else:
                _move_to_new_path(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def _replace(
        self,
        receipt: dict,
        temporary: Path,
        destination: Path,
        previous_fingerprint: str,
    ) -> None:
        # Verify the actual file moved aside, then install without overwriting
        # anything that arrived at the destination in the meantime.
        backup = destination.with_name(f".delivery-{uuid4().hex}.bak")
        receipt.update(backup_name=backup.name, backup_fingerprint=previous_fingerprint)
        self._write(receipt)
        destination.rename(backup)
        try:
            if _fingerprint(backup) != previous_fingerprint:
                raise ValueError(
                    f"The delivery workbook changed while it was being replaced: {destination}"
                )
            _move_to_new_path(temporary, destination)
        except (OSError, ValueError):
            self._restore_replacement(backup, destination)
            raise
        backup.unlink()

    @staticmethod
    def _restore_replacement(backup: Path, destination: Path) -> None:
        try:
            _move_to_new_path(backup, destination)
        except OSError as error:
            raise ValueError(
                f"Could not restore the previous workbook. It is saved at {backup}"
            ) from error

    def _recover_replacement(self, receipt: dict, destination: Path) -> bool:
        backup_name = receipt["backup_name"]
        if not re.fullmatch(r"\.delivery-[a-f0-9]{32}\.bak", backup_name):
            raise ValueError("Invalid saved delivery backup")
        backup = _check_pinned_delivery_path(destination.with_name(backup_name))
        if destination.exists() and _fingerprint(destination) == receipt["fingerprint"]:
            if backup.exists():
                if _fingerprint(backup) != receipt["backup_fingerprint"]:
                    raise ValueError(
                        f"The previous workbook changed during delivery. It is saved at {backup}"
                    )
                backup.unlink()
            return True
        if backup.exists():
            self._restore_replacement(backup, destination)
        return False
