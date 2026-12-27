"""Acceptance check executed by the relocated Windows runtime, without a checkout."""

import argparse
import importlib
import json
import os
import platform
import sys
from pathlib import Path

from report_workbench.distribution.artifacts import file_hash


def payload_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): file_hash(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def check_imports(root: Path) -> None:
    """Check bundled module origins and the reader APIs required by Workbench."""
    for name in (
        "report_workbench",
        "report_workbench.api.app",
        "fastapi",
        "uvicorn",
        "dagster_webserver",
        "dagster_graphql",
        "psutil",
        "report_workbench.dagster_backend.runtime",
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

    from excel_data_reader import BodyPolicy, ExcelReader

    if not callable(getattr(ExcelReader, "find_values_from_anchor", None)):
        raise TypeError(
            "Bundled excel_data_reader must support ExcelReader.find_values_from_anchor"
        )

    for method in ("stop_at", "stop_before"):
        error = f"Bundled excel_data_reader.BodyPolicy.{method} must support header="
        try:
            marker_header = getattr(BodyPolicy, method)(
                "END", header="column1"
            ).marker_header
        except (AttributeError, TypeError) as cause:
            raise ValueError(error) from cause
        if marker_header != "column1":
            raise ValueError(error)

    error = "Bundled excel_data_reader.TableQuery must support column_pattern with Capture and SkipBlank"
    try:
        from excel_data_reader import Capture, SkipBlank, TableQuery

        pattern = (Capture("id"), SkipBlank(), "header")
        query = TableQuery(column_pattern=pattern)
        if query.column_pattern != pattern:
            raise ValueError(error)
    except (ImportError, AttributeError, TypeError) as cause:
        raise ValueError(error) from cause


def run_smoke(root: Path, workspace: Path, imports_only: bool = False) -> dict:
    """Prove native imports, worker/module launch, dbt, and real workbook output."""
    root, workspace = root.resolve(), workspace.resolve()
    if not imports_only and workspace.exists() and any(workspace.iterdir()):
        raise ValueError("Use a new empty acceptance sandbox for full release checks")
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

        from report_workbench.workspace import Workspace

        app = Workspace(workspace, seed_examples=True)
        try:
            import time

            started = time.monotonic()
            app.start_engine()
            result["engine_startup_seconds"] = round(time.monotonic() - started, 3)
            started = time.monotonic()
            launch = app.launch("monthly_sales", "2026-10")
            if launch.get("build_id") != metadata["build_id"]:
                raise RuntimeError("The native run lost its packaged build identity")
            app.wait_for_run(launch["id"], timeout=180)
            result["full_report_seconds"] = round(time.monotonic() - started, 3)
            run = next(run for run in app.runs() if run["id"] == launch["id"])
            if run["status"] != "SUCCESS":
                raise RuntimeError(f"Packaged report failed: {run['console']}")
            output = (
                workspace / "output/monthly_sales/2026-10/reports/monthly_sales.xlsx"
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
            if len(outputs) != 9:
                raise ValueError("Expected nine source/table/report workbook outputs")
            result.update(report="passed", report_total=1400, output_workbooks=9)
            started = time.monotonic()
            rerun = app.launch("monthly_sales", "2026-10", asset_id="summary")
            selected = app.wait_for_run(rerun["id"], timeout=120)
            if selected["status"] != "SUCCESS" or selected["nodes"] != {
                "summary": "SUCCESS"
            }:
                raise RuntimeError(
                    "Packaged selected-asset rerun failed: " + selected["console"]
                )
            result["selected_asset_seconds"] = round(time.monotonic() - started, 3)
            result["selected_asset"] = "passed"
            verify_cancellation(app, result)
        finally:
            app.close()
    if before is not None:
        if before != payload_hashes(root):
            raise ValueError("The packaged runtime was modified during execution")
        result["payload_unchanged"] = True
    return result


def verify_cancellation(app, receipt: dict) -> None:
    """Only the newly created acceptance sandbox is edited for this real dbt check."""
    import time

    import psutil

    report = app.report("monthly_sales")
    original = report["sql"]["summary"]
    report["sql"]["summary"] = (
        "select sum(sin(i)) as total from range(10000000000) as t(i)"
    )
    app.save("monthly_sales", report)
    launch = app.launch("monthly_sales", "2026-10", asset_id="summary")
    tree = app.execution.runtime.process
    assert tree is not None
    deadline = time.monotonic() + 60
    child = None
    while time.monotonic() < deadline and child is None:
        for candidate in psutil.Process(tree.pid).children(recursive=True):
            try:
                command = candidate.cmdline()
                if (
                    "report_workbench.dbt_cli" not in command
                    or "--log-path" not in command
                ):
                    continue
                log = Path(command[command.index("--log-path") + 1]) / "dbt.log"
                if log.exists() and "range(10000000000)" in log.read_text(
                    encoding="utf-8", errors="replace"
                ):
                    child = candidate
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if child is None:
            time.sleep(0.1)
    if child is None:
        raise RuntimeError(
            "Packaged dbt query did not reach the cancellation checkpoint"
        )
    started = time.monotonic()
    app.cancel(launch["id"])
    canceled = app.wait_for_run(launch["id"], timeout=30)
    if canceled["status"] != "CANCELED":
        raise RuntimeError("Packaged cancellation failed: " + canceled["console"])
    child.wait(timeout=10)
    receipt["cancel_seconds"] = round(time.monotonic() - started, 3)
    report = app.report("monthly_sales")
    report["sql"]["summary"] = original
    app.save("monthly_sales", report)
    rerun = app.launch("monthly_sales", "2026-10", asset_id="summary")
    result = app.wait_for_run(rerun["id"], timeout=120)
    if result["status"] != "SUCCESS":
        raise RuntimeError(
            "Packaged rerun after cancellation failed: " + result["console"]
        )
    receipt.update(cancellation="passed", rerun_after_cancel="passed")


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
