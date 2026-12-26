"""Standard-library validation for portable application build artifacts."""

import hashlib
import json
import re
import shutil
import tarfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from zipfile import ZIP_DEFLATED, ZipFile


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def validate_build_id(value: str) -> str:
    reserved = {"CON", "PRN", "AUX", "NUL"}
    reserved |= {
        f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)
    }
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", value)
        or value.endswith(".")
        or value.split(".")[0].upper() in reserved
    ):
        raise ValueError("Build ID must be a plain Windows-compatible directory name")
    return value


def extract_runtime(archive: Path, destination: Path, expected_hash: str) -> None:
    """Verify a pinned Windows Python tarball before creating its destination."""
    if file_hash(archive) != expected_hash:
        raise ValueError("Python runtime checksum does not match the pinned archive")
    with tarfile.open(archive, "r:gz") as package:
        members = package.getmembers()
        for member in members:
            path = PurePosixPath(member.name)
            if (
                not (member.isdir() or member.isfile())
                or path.is_absolute()
                or PureWindowsPath(member.name).drive
                or "\\" in member.name
                or ".." in path.parts
                or not path.parts
                or path.parts[0] != "python"
            ):
                raise ValueError(f"Unsafe Python runtime archive member: {member.name}")
        if not any(
            member.name == "python/python.exe" and member.isfile() for member in members
        ):
            raise ValueError(
                "The archive does not contain a Windows Python interpreter"
            )
        destination.mkdir(parents=True, exist_ok=False)
        try:
            package.extractall(destination, members=members, filter="data")
        except Exception:
            shutil.rmtree(destination)
            raise


def validate_app_wheel(wheel: Path) -> None:
    """Fail a build that would ship without example data or compiled UI assets."""
    required = {
        "report_workbench/__main__.py",
        "report_workbench/cli.py",
        "report_workbench/application.py",
        "report_workbench/runtime/sandbox.py",
        "report_workbench/ui.py",
        "report_workbench/ui_worker.py",
        "report_workbench/workspace.py",
        "report_workbench/api/app.py",
        "report_workbench/api/dependencies.py",
        "report_workbench/api/schemas.py",
        "report_workbench/api/workspace.py",
        "report_workbench/api/reports.py",
        "report_workbench/api/runs.py",
        "report_workbench/dbt_cli.py",
        "report_workbench/packaging_smoke.py",
        "report_workbench/examples/monthly_sales/defs.yaml",
        "report_workbench/examples/monthly_sales/source.xlsx",
        "report_workbench/examples/monthly_sales/template.xlsx",
        "report_workbench/examples/monthly_sales/dbt/dbt_project.yml",
        "report_workbench/examples/monthly_sales/dbt/profiles.yml",
        "report_workbench/examples/monthly_sales/dbt/models/summary.sql",
        "report_workbench/examples/monthly_sales/dbt/models/product_catalog.sql",
        "report_workbench/examples/monthly_sales/dbt/models/regional_targets.sql",
        "report_workbench/examples/monthly_sales/dbt/models/totals.sql",
        "report_workbench/examples/single_row_report/defs.yaml",
        "report_workbench/examples/single_row_report/source.xlsx",
        "report_workbench/examples/single_row_report/template.xlsx",
        "report_workbench/examples/single_row_report/dbt/dbt_project.yml",
        "report_workbench/examples/single_row_report/dbt/profiles.yml",
        "report_workbench/examples/single_row_report/dbt/models/selected_region.sql",
        "report_workbench/ui_static/index.html",
        "report_workbench/ui_static/docs-assets/swagger-ui-bundle.js",
        "report_workbench/ui_static/docs-assets/swagger-ui.css",
        "report_workbench/ui_static/docs-assets/favicon-32x32.png",
        "report_workbench/components/report.py",
        "report_workbench/report_workspace.py",
        "report_workbench/execution/context.py",
        "report_workbench/domain/identifiers.py",
        "report_workbench/ingestion/http/authentication.py",
        "report_workbench/ingestion/outlook/mailbox.py",
        "report_workbench/outputs/artifacts.py",
        "report_workbench/reports/library.py",
        "report_workbench/runtime/filesystem.py",
        "report_workbench/distribution/artifacts.py",
    }
    required |= {
        f"report_workbench/dagster_backend/{name}.py"
        for name in (
            "__init__",
            "models",
            "runtime",
            "owned_process",
            "process_host",
            "windows_job",
            "snapshots",
            "definitions",
            "loader",
            "legacy",
            "graphql",
            "execution",
            "history",
            "freshness",
            "selection",
        )
    }
    with ZipFile(wheel) as package:
        names = set(package.namelist())
        if missing := required - names:
            raise ValueError(
                f"Application wheel is missing required files: {sorted(missing)}"
            )
        html = package.read("report_workbench/ui_static/index.html").decode("utf-8")
        assets = re.findall(r'(?:src|href)="(/assets/[^"?#]+)"', html)
        if not assets or not any(asset.endswith(".js") for asset in assets):
            raise ValueError("The application wheel has no compiled UI script asset")
        for asset in assets:
            if (
                ".." in PurePosixPath(asset).parts
                or f"report_workbench/ui_static{asset}" not in names
            ):
                raise ValueError(
                    f"Application wheel is missing compiled UI asset: {asset}"
                )


def archive_release(payload: Path, archive: Path) -> dict:
    """Create a new archive and manifest without replacing an existing build."""
    metadata = json.loads((payload / "release.json").read_text(encoding="utf-8"))
    build_id = validate_build_id(metadata["build_id"])
    if not (payload / "python/python.exe").is_file():
        raise ValueError("Release has no bundled Windows interpreter")
    files = sorted(path for path in payload.rglob("*") if path.is_file())
    if any(
        path.is_symlink() or not path.resolve().is_relative_to(payload.resolve())
        for path in files
    ):
        raise ValueError(
            "Release files must be inside the payload, without external links"
        )
    # Exclusive creation matters even when another builder races this one.
    with archive.open("xb") as output:
        try:
            with ZipFile(
                output,
                "w",
                compression=ZIP_DEFLATED,
                compresslevel=6,
                strict_timestamps=False,
            ) as package:
                for path in files:
                    package.write(path, path.relative_to(payload).as_posix())
        except Exception:
            output.close()
            archive.unlink(missing_ok=True)
            raise
    return {
        "schema": 1,
        "build_id": build_id,
        "platform": "win-x64",
        "archive": f"releases/{build_id}/{archive.name}",
        "sha256": file_hash(archive),
        "size_bytes": archive.stat().st_size,
    }
