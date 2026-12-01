"""Acceptance check executed by the relocated Windows runtime, without a checkout."""

import argparse
import importlib
import json
import os
import platform
import sys
from pathlib import Path

from my_project.release_artifacts import file_hash


def payload_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): file_hash(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def check_imports(root: Path) -> None:
    """All required modules must come from the release, not a developer environment."""
    for name in (
        "my_project",
        "my_project.api.app",
        "fastapi",
        "uvicorn",
        "dagster",
        "dagster_dbt",
        "dbt.cli.main",
        "duckdb",
        "polars",
        "openpyxl",
        "excel_data_reader",
        "excel_template_writer",
    ):
        module = importlib.import_module(name)
        if not module.__file__ or not Path(module.__file__).resolve().is_relative_to(
            root
        ):
            raise ValueError(f"{name} was not imported from the bundled runtime")


def run_smoke(root: Path, workspace: Path, imports_only: bool = False) -> dict:
    """Prove native imports, worker/module launch, dbt, and real workbook output."""
    root, workspace = root.resolve(), workspace.resolve()
    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise RuntimeError("Native Windows x64 acceptance must run on Windows x64")
    if workspace.is_relative_to(root):
        raise ValueError("The smoke sandbox must be outside the application payload")
    if not Path(sys.executable).resolve().is_relative_to(root):
        raise ValueError("Run this check using the bundled interpreter")
    metadata = json.loads((root / "release.json").read_text(encoding="utf-8"))
    if platform.python_version() != metadata["runtime"]["python_version"]:
        raise ValueError("Bundled Python version does not match release metadata")
    # Installation already verifies the archive's size and SHA-256. The launch
    # probe checks imports; full before/after scans belong to build acceptance.
    before = None if imports_only else payload_hashes(root)
    check_imports(root)
    result = {
        "build_id": metadata["build_id"],
        "native_windows": True,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "imports": "passed",
    }
    if not imports_only:
        from openpyxl import load_workbook

        from my_project.ui import Workspace

        app = Workspace(workspace)
        try:
            launch = app.launch("monthly_sales", "2026-10")
            assert app.process is not None
            app.process.wait(timeout=180)
            run = next(run for run in app.runs() if run["id"] == launch["id"])
            if run["status"] != "SUCCESS":
                raise RuntimeError(f"Packaged report failed: {run['console']}")
            output = (
                workspace / "resources/monthly_sales/reports/2026-10/monthly_sales.xlsx"
            )
            book = load_workbook(output, data_only=True)
            try:
                if book.active is None:
                    raise ValueError("Packaged report has no worksheet")
                total = book.active.cell(book.active.max_row, 2).value
                if total != 1400:
                    raise ValueError(
                        f"Packaged report total was {total}, expected 1400"
                    )
            finally:
                book.close()
            outputs = app.outputs("monthly_sales", "2026-10")
            if len(outputs) != 6:
                raise ValueError("Expected six source/table/report workbook outputs")
            result.update(report="passed", report_total=1400, output_workbooks=6)
        finally:
            app.close()
    if before is not None:
        if before != payload_hashes(root):
            raise ValueError("The packaged runtime was modified during execution")
        result["payload_unchanged"] = True
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--imports-only", action="store_true")
    args = parser.parse_args()
    if args.receipt.resolve().is_relative_to(args.release.resolve()):
        parser.error("Write the acceptance receipt outside the application payload")
    receipt = run_smoke(args.release, args.workspace, args.imports_only)
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
