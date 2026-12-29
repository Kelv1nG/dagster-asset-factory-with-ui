"""Reserve generated directories for one sandbox before any workbook is written."""

import json
import re
from pathlib import Path
from uuid import uuid4

from report_workbench.outputs.layout import exact_path

MARKER = ".wb-owner"


def output_identity(
    report: str, location: str, period: str, stage: str, variant: str | None = None
) -> tuple[str, ...]:
    identity = (report, location, period, stage)
    return identity if variant is None else (*identity, variant)


def sandbox_owner(sandbox: Path) -> str:
    path = exact_path(sandbox / "state/output-owner.json")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as stream:
                json.dump({"owner": uuid4().hex}, stream)
        except FileExistsError:
            pass
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["owner"]
    except (ValueError, KeyError) as error:
        raise ValueError("Sandbox output ownership record is incomplete") from error
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("Invalid sandbox output ownership record")
    return value


def existing_outputs(directory: Path, stage: str):
    if stage == "monitoring":
        return (
            (path for path in directory.iterdir() if path.name != MARKER)
            if directory.exists()
            else iter(())
        )
    if stage in {"sources", "processed"}:
        # Source add-ons can publish any extension. Mail publishes subject-named JSON and HTML here.
        return (
            path
            for path in directory.glob("*")
            if path.is_file() and path.name != MARKER
        )
    return directory.glob("*.xlsx")


def check_directory(
    sandbox: Path,
    directory: Path,
    identity: tuple[str, ...],
    known_paths: set[Path],
    *,
    create_owner: bool = True,
) -> dict:
    owner = None
    if create_owner or exact_path(sandbox / "state/output-owner.json").exists():
        owner = sandbox_owner(sandbox)
    expected = {"owner": owner, "identity": list(identity)}
    marker = exact_path(directory / MARKER)
    if marker.exists():
        try:
            existing = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(
                f"Output folder ownership is incomplete or unavailable: {directory}"
            ) from error
        if existing != expected:
            raise ValueError(
                f"Output folder belongs to another sandbox or report: {directory}"
            )
        return expected
    for path in existing_outputs(directory, identity[3]):
        if path not in known_paths:
            kind = "workbook" if path.suffix.lower() == ".xlsx" else "file"
            raise ValueError(
                f"Output folder contains an unowned existing {kind}: {path}. Choose an empty output folder."
            )
    return expected


def claim_directory(
    sandbox: Path,
    directory: Path,
    identity: tuple[str, ...],
    known_paths: set[Path],
) -> None:
    expected = check_directory(sandbox, directory, identity, known_paths)
    directory.mkdir(parents=True, exist_ok=True)
    marker = exact_path(directory / MARKER)
    try:
        # Exclusive creation arbitrates two sandboxes whose preflight both saw
        # an empty destination. A loser must stop before writing a workbook.
        with marker.open("x", encoding="utf-8") as stream:
            json.dump(expected, stream)
    except FileExistsError:
        check_directory(sandbox, directory, identity, known_paths)
